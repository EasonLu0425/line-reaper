"""LLM classifier wrapper with schema validation + retry-on-invalid-output.

`llm_call` is injected (a `Callable[[str], str]` that takes a prompt and
returns the raw text response) so tests never hit a real API. In production
this is populated with a thin wrapper around the Anthropic Claude API --
see `default_llm_call` below.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from pydantic import ValidationError

from app.models.domain import ClassifierResult

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-sonnet-5"


def default_llm_call(api_key: str, model: str = DEFAULT_MODEL) -> Callable[[str], str]:
    """Build a real `llm_call` backed by the Anthropic Claude API.

    Returned as a closure so `Classifier` only ever depends on the
    `Callable[[str], str]` shape, keeping the Anthropic SDK import local to
    where it is actually needed (and out of the unit test import graph).
    """

    def _call(prompt: str) -> str:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=model,
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        )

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
