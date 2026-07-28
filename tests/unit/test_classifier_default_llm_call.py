"""Unit tests for app.services.classifier.default_llm_call and
resolve_llm_provider.

Added to close a coverage gap: tests/unit/test_classifier.py only exercises
the `Classifier` class with an injected fake `llm_call`; `default_llm_call`
(the real Anthropic/OpenAI/Gemini wrappers) had no test. All three
providers are supported side by side (see module docstring in
app/services/classifier.py) -- the caller's `provider` explicit override
wins, otherwise whichever API key is non-empty is auto-detected (Anthropic
takes priority over OpenAI, which takes priority over Gemini, if more than
one is set). The `anthropic`/`openai`/`google.genai` SDK calls themselves
are always mocked so no real network/API call is ever made.
"""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.classifier import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_MODEL,
    default_llm_call,
    resolve_llm_provider,
)


class TestResolveLlmProvider:
    def test_explicit_provider_wins_over_keys(self):
        assert (
            resolve_llm_provider(anthropic_api_key="a", openai_api_key="o", provider="openai")
            == "openai"
        )

    def test_auto_detects_anthropic_when_only_anthropic_key_set(self):
        assert resolve_llm_provider(anthropic_api_key="a", openai_api_key="") == "anthropic"

    def test_auto_detects_openai_when_only_openai_key_set(self):
        assert resolve_llm_provider(anthropic_api_key="", openai_api_key="o") == "openai"

    def test_auto_detects_gemini_when_only_gemini_key_set(self):
        assert resolve_llm_provider(gemini_api_key="g") == "gemini"

    def test_anthropic_takes_priority_when_both_keys_set_and_no_override(self):
        assert resolve_llm_provider(anthropic_api_key="a", openai_api_key="o") == "anthropic"

    def test_openai_takes_priority_over_gemini_when_no_override(self):
        assert resolve_llm_provider(openai_api_key="o", gemini_api_key="g") == "openai"

    def test_raises_when_no_key_or_provider_set(self):
        with pytest.raises(ValueError):
            resolve_llm_provider(anthropic_api_key="", openai_api_key="", gemini_api_key="")

    def test_raises_on_unknown_provider_override(self):
        with pytest.raises(ValueError):
            resolve_llm_provider(anthropic_api_key="a", provider="mistral")


class TestDefaultLlmCallAnthropic:
    def test_builds_prompt_call_and_extracts_text_blocks(self, monkeypatch):
        fake_text_block = SimpleNamespace(type="text", text='{"is_action_item": true}')
        fake_response = SimpleNamespace(content=[fake_text_block])

        fake_client = MagicMock()
        fake_client.messages.create.return_value = fake_response

        fake_anthropic_module = SimpleNamespace(Anthropic=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic_module)

        llm_call = default_llm_call(anthropic_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == '{"is_action_item": true}'
        fake_anthropic_module.Anthropic.assert_called_once_with(api_key="fake-key")
        fake_client.messages.create.assert_called_once()
        _, kwargs = fake_client.messages.create.call_args
        assert kwargs["model"] == DEFAULT_ANTHROPIC_MODEL
        assert kwargs["messages"] == [{"role": "user", "content": "some prompt"}]

    def test_ignores_non_text_content_blocks(self, monkeypatch):
        fake_text_block = SimpleNamespace(type="text", text="hello")
        fake_other_block = SimpleNamespace(type="image", text="ignored")
        fake_response = SimpleNamespace(content=[fake_other_block, fake_text_block])

        fake_client = MagicMock()
        fake_client.messages.create.return_value = fake_response

        fake_anthropic_module = SimpleNamespace(Anthropic=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic_module)

        llm_call = default_llm_call(anthropic_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == "hello"


class TestDefaultLlmCallOpenAI:
    def test_builds_prompt_call_and_extracts_message_content(self, monkeypatch):
        fake_message = SimpleNamespace(content='{"is_action_item": true}')
        fake_choice = SimpleNamespace(message=fake_message)
        fake_response = SimpleNamespace(choices=[fake_choice])

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_response

        fake_openai_module = SimpleNamespace(OpenAI=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "openai", fake_openai_module)

        llm_call = default_llm_call(openai_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == '{"is_action_item": true}'
        fake_openai_module.OpenAI.assert_called_once_with(api_key="fake-key")
        fake_client.chat.completions.create.assert_called_once()
        _, kwargs = fake_client.chat.completions.create.call_args
        assert kwargs["model"] == DEFAULT_OPENAI_MODEL
        assert kwargs["messages"] == [{"role": "user", "content": "some prompt"}]

    def test_returns_empty_string_when_content_is_none(self, monkeypatch):
        fake_message = SimpleNamespace(content=None)
        fake_choice = SimpleNamespace(message=fake_message)
        fake_response = SimpleNamespace(choices=[fake_choice])

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_response

        fake_openai_module = SimpleNamespace(OpenAI=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "openai", fake_openai_module)

        llm_call = default_llm_call(openai_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == ""

    def test_explicit_provider_override_picks_openai_even_with_anthropic_key_set(
        self, monkeypatch
    ):
        fake_message = SimpleNamespace(content="hello")
        fake_choice = SimpleNamespace(message=fake_message)
        fake_response = SimpleNamespace(choices=[fake_choice])

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_response

        fake_openai_module = SimpleNamespace(OpenAI=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "openai", fake_openai_module)

        llm_call = default_llm_call(
            anthropic_api_key="also-set", openai_api_key="fake-key", provider="openai"
        )
        result = llm_call("some prompt")

        assert result == "hello"
        fake_openai_module.OpenAI.assert_called_once_with(api_key="fake-key")


class TestDefaultLlmCallGemini:
    def test_builds_prompt_call_and_extracts_response_text(self, monkeypatch):
        fake_response = SimpleNamespace(text='{"is_action_item": true}')

        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_response

        fake_genai_module = SimpleNamespace(Client=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai_module)

        llm_call = default_llm_call(gemini_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == '{"is_action_item": true}'
        fake_genai_module.Client.assert_called_once_with(api_key="fake-key")
        fake_client.models.generate_content.assert_called_once_with(
            model=DEFAULT_GEMINI_MODEL, contents="some prompt"
        )

    def test_returns_empty_string_when_text_is_none(self, monkeypatch):
        fake_response = SimpleNamespace(text=None)

        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_response

        fake_genai_module = SimpleNamespace(Client=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai_module)

        llm_call = default_llm_call(gemini_api_key="fake-key")
        result = llm_call("some prompt")

        assert result == ""

    def test_explicit_provider_override_picks_gemini_even_with_other_keys_set(self, monkeypatch):
        fake_response = SimpleNamespace(text="hello")

        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_response

        fake_genai_module = SimpleNamespace(Client=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai_module)

        llm_call = default_llm_call(
            anthropic_api_key="also-set",
            openai_api_key="also-set",
            gemini_api_key="fake-key",
            provider="gemini",
        )
        result = llm_call("some prompt")

        assert result == "hello"
        fake_genai_module.Client.assert_called_once_with(api_key="fake-key")

    def test_explicit_model_override_is_used_over_default(self, monkeypatch):
        fake_response = SimpleNamespace(text="hello")

        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_response

        fake_genai_module = SimpleNamespace(Client=MagicMock(return_value=fake_client))
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai_module)

        llm_call = default_llm_call(gemini_api_key="fake-key", model="gemini-2.5-pro")
        llm_call("some prompt")

        fake_client.models.generate_content.assert_called_once_with(
            model="gemini-2.5-pro", contents="some prompt"
        )
