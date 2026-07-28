"""LLM classifier wrapper with schema validation + retry-on-invalid-output.

`llm_call` is injected (a `Callable[[str], str]` that takes a prompt and
returns the raw text response) so tests never hit a real API. In production
this is populated with a thin wrapper around the Anthropic Claude API, the
OpenAI Chat Completions API, or the Google Gemini API -- see
`default_llm_call` and `resolve_llm_provider` below. All three providers are
supported side by side so an operator can use whichever API key they have.
"""

from __future__ import annotations

import json
import logging
from typing import Callable, Optional

from pydantic import ValidationError

from app.models.classifier import ClassifierResult

logger = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def resolve_llm_provider(
    anthropic_api_key: str = "",
    openai_api_key: str = "",
    gemini_api_key: str = "",
    provider: str = "",
) -> str:
    """Decide which LLM provider to use.

    An explicit `provider` ("anthropic", "openai", or "gemini") always
    wins. Otherwise, auto-detect from whichever API key is non-empty --
    Anthropic takes priority over OpenAI, which takes priority over
    Gemini, if more than one is set (arbitrary but documented tie-break;
    set `provider` explicitly to force a specific one). Raises
    `ValueError` if no key is set, or if `provider` is set to something
    unrecognized.
    """
    if provider:
        if provider not in ("anthropic", "openai", "gemini"):
            raise ValueError(
                f"Unknown llm_provider: {provider!r} (expected 'anthropic', 'openai', or 'gemini')"
            )
        return provider
    if anthropic_api_key:
        return "anthropic"
    if openai_api_key:
        return "openai"
    if gemini_api_key:
        return "gemini"
    raise ValueError(
        "No LLM provider configured -- set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY"
    )


def default_llm_call(
    anthropic_api_key: str = "",
    openai_api_key: str = "",
    gemini_api_key: str = "",
    provider: str = "",
    model: Optional[str] = None,
) -> Callable[[str], str]:
    """Build a real `llm_call` backed by whichever provider `resolve_llm_provider`
    picks (explicit `provider` override, or auto-detected from which API key
    is set).

    Returned as a closure so `Classifier` only ever depends on the
    `Callable[[str], str]` shape, keeping the provider SDK imports local to
    where they are actually needed (and out of the unit test import graph).
    """
    resolved = resolve_llm_provider(anthropic_api_key, openai_api_key, gemini_api_key, provider)

    if resolved == "anthropic":
        chosen_model = model or DEFAULT_ANTHROPIC_MODEL

        def _call(prompt: str) -> str:
            import anthropic

            client = anthropic.Anthropic(api_key=anthropic_api_key)
            response = client.messages.create(
                model=chosen_model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
            return "".join(
                block.text for block in response.content if getattr(block, "type", None) == "text"
            )

        return _call

    if resolved == "gemini":
        chosen_model = model or DEFAULT_GEMINI_MODEL

        def _call(prompt: str) -> str:
            from google import genai

            client = genai.Client(api_key=gemini_api_key)
            response = client.models.generate_content(model=chosen_model, contents=prompt)
            return response.text or ""

        return _call

    chosen_model = model or DEFAULT_OPENAI_MODEL

    def _call(prompt: str) -> str:
        import openai

        client = openai.OpenAI(api_key=openai_api_key)
        response = client.chat.completions.create(
            model=chosen_model,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.choices[0].message.content or ""

    return _call


class BatchClassifier:
    """Classifies a whole batch of messages (e.g. one alerting-scan window's
    worth of a room's messages) in a single `llm_call`, instead of one call
    per message.

    Replaces the old one-message-per-call `Classifier` for
    `app.services.alerting.scan_and_alert`: that design relied on a
    keyword-based prescreen (`is_candidate`) to decide which messages were
    even worth an LLM call, which meant any message not matching the
    keyword list was silently never classified at all, no matter how
    urgent. Sending every message in the window to the LLM in one batched
    call removes that recall gap, and -- because cost is now one call per
    scan per room rather than one call per candidate message -- is also
    cheaper for busy rooms.
    """
    def __init__(self, llm_call: Callable[[str], str], max_retries: int = 2) -> None:
        self._llm_call = llm_call
        self._max_retries = max_retries

    def classify_batch(
        self, prompt: str, expected_message_ids: set[int]
    ) -> dict[int, ClassifierResult]:
        """Call `llm_call(prompt)`, parse the response as a JSON array, and
        validate each entry against ClassifierResult, keyed by its
        `message_id` field (see `app.services.alerting._build_batch_prompt`
        for the prompt/response contract).

        Retries up to `max_retries` times if the response is malformed OR
        does not cover exactly `expected_message_ids` -- missing or extra
        ids both count as invalid, since every input message must get
        exactly one verdict back. Raises the last error once retries are
        exhausted.
        """
        last_error: Exception = ValueError("classify_batch: max_retries must be >= 1")
        attempts = max(1, self._max_retries)

        for _ in range(attempts):
            raw_response = self._llm_call(prompt)
            try:
                data = json.loads(_strip_json_code_fence(raw_response))
                if not isinstance(data, list):
                    raise ValueError(f"batch response is not a JSON array: {raw_response!r}")

                results: dict[int, ClassifierResult] = {}
                for entry in data:
                    message_id = int(entry["message_id"])
                    results[message_id] = ClassifierResult.model_validate(entry)

                if set(results.keys()) != expected_message_ids:
                    raise ValueError(
                        f"batch response covered message_ids {sorted(results.keys())}, "
                        f"expected exactly {sorted(expected_message_ids)}"
                    )
                return results
            except (json.JSONDecodeError, ValidationError, ValueError, KeyError, TypeError) as exc:
                last_error = exc
                continue

        logger.error(
            "BatchClassifier exhausted %d retries without a valid response; raising %s",
            attempts,
            type(last_error).__name__,
        )
        raise last_error


def _strip_json_code_fence(text: str) -> str:
    """Strip a ```json ... ``` (or bare ``` ... ```) markdown code fence that
    some LLMs wrap JSON responses in even when explicitly asked for "JSON
    only" (observed from gpt-4o-mini in practice). Returns `text` unchanged
    if it isn't fenced.
    """
    stripped = text.strip()
    if not stripped.startswith("```"):
        return text

    stripped = stripped[3:]
    if stripped[:4].lower() == "json":
        stripped = stripped[4:]
    if stripped.endswith("```"):
        stripped = stripped[:-3]
    return stripped.strip()
