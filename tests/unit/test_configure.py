"""Unit tests for jobs.configure (interactive .env settings wizard)."""

from unittest.mock import patch

from jobs import configure


class TestMask:
    def test_empty_shows_empty_marker(self):
        assert configure._mask("") == "(empty)"

    def test_short_value_fully_masked(self):
        assert configure._mask("abcd") == "****"

    def test_long_value_shows_head_and_tail_only(self):
        masked = configure._mask("sk-1234567890abcdef")
        assert masked == "sk-1...cdef"
        assert "1234567890ab" not in masked


class TestPromptChoice:
    def test_enter_keeps_current(self):
        with patch("builtins.input", return_value=""):
            result = configure._prompt_choice("Pick", ["a", "b", "c"], "b")
        assert result == "b"

    def test_valid_number_selects_option(self):
        with patch("builtins.input", return_value="2"):
            result = configure._prompt_choice("Pick", ["a", "b", "c"], "a")
        assert result == "b"

    def test_invalid_input_keeps_current(self):
        with patch("builtins.input", return_value="not-a-number"):
            result = configure._prompt_choice("Pick", ["a", "b", "c"], "a")
        assert result == "a"

    def test_out_of_range_number_keeps_current(self):
        with patch("builtins.input", return_value="99"):
            result = configure._prompt_choice("Pick", ["a", "b", "c"], "a")
        assert result == "a"


class TestRunAndWriteEnv:
    def test_run_writes_selected_provider_and_model(self, tmp_path):
        env_path = tmp_path / ".env"
        # Sequence: LINE_CHANNEL_ID, SECRET, TOKEN, ANTHROPIC_KEY, OPENAI_KEY,
        # LLM_PROVIDER(choice), LLM_MODEL(choice), MANAGER_ROLE, MANAGER_SECRET, DB_PATH
        answers = ["G1", "", "", "", "sk-test", "3", "1", "業務部經理", "shagalaga", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["LINE_CHANNEL_ID"] == "G1"
        assert values["OPENAI_API_KEY"] == "sk-test"
        assert values["LLM_PROVIDER"] == "openai"
        assert values["LLM_MODEL"] == configure.OPENAI_MODEL_CHOICES[0]
        assert values["MANAGER_ROLE"] == "業務部經理"
        assert values["MANAGER_REGISTRATION_SECRET"] == "shagalaga"

    def test_write_env_preserves_unmanaged_keys(self, tmp_path):
        env_path = tmp_path / ".env"
        values = {key: "" for key in configure.FIELD_ORDER}
        values["LINE_CHANNEL_ID"] = "G1"
        values["CUSTOM_EXTRA_VAR"] = "keep-me"

        configure.write_env(values, env_path=env_path)

        content = env_path.read_text()
        assert "LINE_CHANNEL_ID=G1" in content
        assert "CUSTOM_EXTRA_VAR=keep-me" in content

    def test_run_prefills_from_existing_env_file(self, tmp_path):
        env_path = tmp_path / ".env"
        env_path.write_text("LINE_CHANNEL_ID=existing-id\nLLM_PROVIDER=anthropic\n")

        # Every prompt just presses Enter (keep current) -- LLM_MODEL has no
        # existing value, so it also stays empty (not auto-filled).
        with patch("builtins.input", return_value=""):
            values = configure.run(env_path=env_path)

        assert values["LINE_CHANNEL_ID"] == "existing-id"
        assert values["LLM_PROVIDER"] == "anthropic"
        assert values["LLM_MODEL"] == ""
