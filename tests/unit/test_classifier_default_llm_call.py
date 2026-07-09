"""Unit tests for app.services.classifier.default_llm_call.

Added to close a coverage gap: tests/unit/test_classifier.py only exercises
the `Classifier` class with an injected fake `llm_call`; `default_llm_call`
(the real Anthropic Claude API wrapper) had no test. The `anthropic` SDK
call itself is mocked so no real network/API call is ever made.
"""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services.classifier import DEFAULT_MODEL, default_llm_call


class TestDefaultLlmCall:
    def test_builds_prompt_call_and_extracts_text_blocks(self, monkeypatch):
        fake_text_block = SimpleNamespace(type="text", text='{"is_action_item": true}')
        fake_response = SimpleNamespace(content=[fake_text_block])

        fake_client = MagicMock()
        fake_client.messages.create.return_value = fake_response

        fake_anthropic_module = SimpleNamespace(Anthropic=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic_module)

        llm_call = default_llm_call(api_key="fake-key")
        result = llm_call("some prompt")

        assert result == '{"is_action_item": true}'
        fake_anthropic_module.Anthropic.assert_called_once_with(api_key="fake-key")
        fake_client.messages.create.assert_called_once()
        _, kwargs = fake_client.messages.create.call_args
        assert kwargs["model"] == DEFAULT_MODEL
        assert kwargs["messages"] == [{"role": "user", "content": "some prompt"}]

    def test_ignores_non_text_content_blocks(self, monkeypatch):
        fake_text_block = SimpleNamespace(type="text", text="hello")
        fake_other_block = SimpleNamespace(type="image", text="ignored")
        fake_response = SimpleNamespace(content=[fake_other_block, fake_text_block])

        fake_client = MagicMock()
        fake_client.messages.create.return_value = fake_response

        fake_anthropic_module = SimpleNamespace(Anthropic=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic_module)

        llm_call = default_llm_call(api_key="fake-key")
        result = llm_call("some prompt")

        assert result == "hello"
