"""Builds a `Callable[[str], str]` backed by a local `claude` CLI subprocess.

This is the "claude_cli" `ANALYSIS_MODE` backend (see
`app.services.llm_backend.build_llm_call`): instead of calling a hosted LLM
API (Anthropic/OpenAI/Gemini, `app.services.classifier.default_llm_call`),
it shells out to an already-authenticated local `claude` CLI session
(`claude -p ... --output-format json`) and extracts the final assistant
text from the CLI's JSON envelope.

Returned as the exact same `Callable[[str], str]` shape `BatchClassifier`
and `summarize_room` already depend on, so both action-item detection and
daily summaries work under this mode with no separate code path.
"""

from __future__ import annotations

import json
import subprocess
from typing import Callable, Optional


def build_claude_cli_call(model: Optional[str] = None, timeout: int = 120) -> Callable[[str], str]:
    """Build an `llm_call` closure that runs `prompt` through a local
    `claude -p` subprocess instead of a hosted API call.

    `model`, if given, is passed through as `--model` (overriding the CLI's
    own default). `timeout` is the subprocess timeout in seconds; a
    `subprocess.TimeoutExpired` is allowed to propagate uncaught, matching
    how callers already handle arbitrary exceptions from `llm_call`.
    """

    def _call(prompt: str) -> str:
        cmd = ["claude", "-p", prompt, "--output-format", "json"]
        if model:
            cmd += ["--model", model]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

        if result.returncode != 0:
            raise RuntimeError(
                f"claude CLI exited with code {result.returncode}: {result.stderr}"
            )

        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"claude CLI stdout was not valid JSON: {result.stdout!r}"
            ) from exc

        if payload.get("is_error"):
            raise RuntimeError(f"claude CLI reported is_error: {payload!r}")

        return payload["result"]

    return _call
