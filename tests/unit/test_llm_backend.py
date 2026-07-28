"""Unit tests for app.services.llm_backend.build_llm_call -- the single
dispatch point run_alert_scan and run_daily_summary both use to build the
`Callable[[str], str]` they hand to BatchClassifier / summarize_room.
"""

from __future__ import annotations

from unittest.mock import patch

from app.config import Settings
from app.services.llm_backend import build_llm_call


class TestBuildLlmCallClaudeCliMode:
    def test_claude_cli_mode_builds_claude_cli_call_with_model(self):
        settings = Settings(analysis_mode="claude_cli", llm_model="claude-opus-4-8")

        with patch("app.services.llm_backend.build_claude_cli_call") as mock_build:
            mock_build.return_value = lambda prompt: "cli result"
            result = build_llm_call(settings)

        mock_build.assert_called_once_with(model="claude-opus-4-8")
        assert result("any prompt") == "cli result"

    def test_claude_cli_mode_with_empty_llm_model_passes_none(self):
        settings = Settings(analysis_mode="claude_cli", llm_model="")

        with patch("app.services.llm_backend.build_claude_cli_call") as mock_build:
            mock_build.return_value = lambda prompt: "cli result"
            build_llm_call(settings)

        mock_build.assert_called_once_with(model=None)


class TestBuildLlmCallLlmMode:
    def test_llm_mode_calls_default_llm_call_with_settings_passthrough(self):
        settings = Settings(
            analysis_mode="llm",
            anthropic_api_key="ak",
            openai_api_key="ok",
            gemini_api_key="gk",
            llm_provider="anthropic",
            llm_model="claude-sonnet-5",
        )

        with patch("app.services.llm_backend.default_llm_call") as mock_default:
            mock_default.return_value = lambda prompt: "api result"
            result = build_llm_call(settings)

        mock_default.assert_called_once_with(
            anthropic_api_key="ak",
            openai_api_key="ok",
            gemini_api_key="gk",
            provider="anthropic",
            model="claude-sonnet-5",
        )
        assert result("any prompt") == "api result"

    def test_llm_mode_with_empty_llm_model_passes_none(self):
        settings = Settings(analysis_mode="llm", anthropic_api_key="ak", llm_model="")

        with patch("app.services.llm_backend.default_llm_call") as mock_default:
            mock_default.return_value = lambda prompt: "api result"
            build_llm_call(settings)

        _args, kwargs = mock_default.call_args
        assert kwargs["model"] is None
