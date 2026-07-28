"""Unit tests for app.services.claude_cli.build_claude_cli_call.

Patches app.services.claude_cli.subprocess.run so no real `claude` CLI
invocation happens -- these tests only verify the subprocess command
construction and JSON-envelope parsing/error handling.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from app.services.claude_cli import build_claude_cli_call


def _fake_completed_process(returncode: int = 0, stdout: str = "", stderr: str = ""):
    class _Result:
        pass

    result = _Result()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


class TestBuildClaudeCliCallCommand:
    def test_command_built_without_model_when_none(self):
        call = build_claude_cli_call(model=None)
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(
                stdout=json.dumps({"result": "ok", "is_error": False})
            )
            call("hello prompt")

        args, kwargs = mock_run.call_args
        cmd = args[0]
        assert cmd == ["claude", "-p", "hello prompt", "--output-format", "json"]
        assert kwargs["capture_output"] is True
        assert kwargs["text"] is True
        assert kwargs["timeout"] == 120

    def test_command_built_with_model_when_given(self):
        call = build_claude_cli_call(model="claude-opus-4-8", timeout=30)
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(
                stdout=json.dumps({"result": "ok", "is_error": False})
            )
            call("hello prompt")

        args, kwargs = mock_run.call_args
        cmd = args[0]
        assert cmd == [
            "claude",
            "-p",
            "hello prompt",
            "--output-format",
            "json",
            "--model",
            "claude-opus-4-8",
        ]
        assert kwargs["timeout"] == 30


class TestBuildClaudeCliCallResult:
    def test_successful_case_returns_result_field(self):
        call = build_claude_cli_call()
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(
                stdout=json.dumps({"result": "the answer", "is_error": False})
            )
            output = call("prompt")

        assert output == "the answer"

    def test_raises_runtime_error_on_nonzero_returncode(self):
        call = build_claude_cli_call()
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(
                returncode=1, stderr="boom: something broke"
            )
            with pytest.raises(RuntimeError, match="boom: something broke"):
                call("prompt")

    def test_raises_runtime_error_when_is_error_true(self):
        call = build_claude_cli_call()
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(
                stdout=json.dumps({"result": None, "is_error": True, "message": "nope"})
            )
            with pytest.raises(RuntimeError):
                call("prompt")

    def test_raises_runtime_error_when_stdout_is_not_valid_json(self):
        call = build_claude_cli_call()
        with patch("app.services.claude_cli.subprocess.run") as mock_run:
            mock_run.return_value = _fake_completed_process(stdout="not json at all")
            with pytest.raises(RuntimeError):
                call("prompt")
