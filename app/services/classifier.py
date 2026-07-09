"""LLM classifier wrapper with schema validation + retry-on-invalid-output.

`llm_call` is injected (a `Callable[[str], str]` that takes a prompt and
returns the raw text response) so tests never hit a real API. In production
this is populated with a thin wrapper around either the Anthropic Claude API
or the OpenAI Chat Completions API -- see `default_llm_call` and
`resolve_llm_provider` below. Both providers are supported side by side so
an operator can use whichever API key they have.
"""

from __future__ import annotations

import json
import logging
from typing import Callable, Optional

from pydantic import ValidationError

from app.models.domain import ClassifierResult

logger = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


def resolve_llm_provider(
    anthropic_api_key: str = "", openai_api_key: str = "", provider: str = ""
) -> str:
    """Decide which LLM provider to use.

    An explicit `provider` ("anthropic" or "openai") always wins. Otherwise,
    auto-detect from whichever API key is non-empty -- Anthropic takes
    priority if both are set (arbitrary but documented tie-break; set
    `provider` explicitly to force the other one). Raises `ValueError` if
    neither key is set, or if `provider` is set to something unrecognized.
    """
    if provider:
        if provider not in ("anthropic", "openai"):
            raise ValueError(f"Unknown llm_provider: {provider!r} (expected 'anthropic' or 'openai')")
        return provider
    if anthropic_api_key:
        return "anthropic"
    if openai_api_key:
        return "openai"
    raise ValueError(
        "No LLM provider configured -- set ANTHROPIC_API_KEY or OPENAI_API_KEY"
    )


def default_llm_call(
    anthropic_api_key: str = "",
    openai_api_key: str = "",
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
    resolved = resolve_llm_provider(anthropic_api_key, openai_api_key, provider)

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


class Classifier:
    def __init__(self, llm_call: Callable[[str], str], max_retries: int = 2) -> None:
        self._llm_call = llm_call
        self._max_retries = max_retries

    def classify(self, prompt: str) -> ClassifierResult:
        """Call `llm_call(prompt)`, validate the JSON response against
        ClassifierResult, retrying up to `max_retries` times on invalid
        output before ultimately raising a pydantic ValidationError.
        """
        last_error: ValidationError
        attempts = max(1, self._max_retries)

        for _ in range(attempts):
            raw_response = self._llm_call(prompt)
            try:
                data = json.loads(raw_response)
                return ClassifierResult.model_validate(data)
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = exc if isinstance(exc, ValidationError) else _as_validation_error(exc)
                continue

        logger.error(
            "Classifier exhausted %d retries without a valid response; raising %s",
            attempts,
            type(last_error).__name__,
        )
        raise last_error


def _as_validation_error(exc: json.JSONDecodeError) -> ValidationError:
    """Wrap a JSON decode failure as a pydantic ValidationError so callers
    only ever need to catch one exception type when retries are exhausted.
    """
    try:
        ClassifierResult.model_validate({})
    except ValidationError as validation_error:
        return validation_error
    raise exc  # pragma: no cover - unreachable, ClassifierResult always requires fields
