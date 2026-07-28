"""Single dispatch point for building the `llm_call` that both
`jobs.run_alert_scan` (via `BatchClassifier`) and `jobs.run_daily_summary`
(via `summarize_room`) hand off to -- picks between a hosted LLM API
(`ANALYSIS_MODE=llm`) and a local `claude` CLI subprocess
(`ANALYSIS_MODE=claude_cli`), per `Settings.analysis_mode`.

Both branches return the exact same `Callable[[str], str]` shape, so this
one switch is all that's needed for `claude_cli` mode to work for both
action-item detection and daily summaries.
"""

from __future__ import annotations

from typing import Callable

from app.config import Settings
from app.services.claude_cli import build_claude_cli_call
from app.services.classifier import default_llm_call


def build_llm_call(settings: Settings) -> Callable[[str], str]:
    if settings.analysis_mode == "claude_cli":
        return build_claude_cli_call(model=settings.llm_model or None)

    return default_llm_call(
        anthropic_api_key=settings.anthropic_api_key,
        openai_api_key=settings.openai_api_key,
        gemini_api_key=settings.gemini_api_key,
        provider=settings.llm_provider,
        model=settings.llm_model or None,
    )
