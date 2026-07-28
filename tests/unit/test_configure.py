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
        # Sequence: LINE_CHANNEL_ID, SECRET, TOKEN, OPENSEARCH_URL,
        # OPENSEARCH_USERNAME, OPENSEARCH_PASSWORD, ANALYSIS_MODE(choice),
        # ANTHROPIC_KEY, OPENAI_KEY, GEMINI_KEY, LLM_PROVIDER(choice),
        # LLM_MODEL(choice), MANAGER_ROLE, MANAGER_SECRET,
        # MANAGER_LINE_USER_ID
        answers = ["G1", "", "", "", "", "", "1", "", "sk-test", "", "3", "1", "業務部經理", "shagalaga", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["LINE_CHANNEL_ID"] == "G1"
        assert values["ANALYSIS_MODE"] == "llm"
        assert values["OPENAI_API_KEY"] == "sk-test"
        assert values["LLM_PROVIDER"] == "openai"
        assert values["LLM_MODEL"] == configure.OPENAI_MODEL_CHOICES[0]
        assert values["MANAGER_ROLE"] == "業務部經理"
        assert values["MANAGER_REGISTRATION_SECRET"] == "shagalaga"

    def test_run_writes_gemini_provider_and_model(self, tmp_path):
        env_path = tmp_path / ".env"
        # LLM_PROVIDER choice "4" = "gemini" in ["", "anthropic", "openai", "gemini"]
        answers = ["G1", "", "", "", "", "", "1", "", "", "gm-test", "4", "1", "", "", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["GEMINI_API_KEY"] == "gm-test"
        assert values["LLM_PROVIDER"] == "gemini"
        assert values["LLM_MODEL"] == configure.GEMINI_MODEL_CHOICES[0]

    def test_run_claude_cli_mode_skips_llm_key_prompts(self, tmp_path):
        env_path = tmp_path / ".env"
        # ANALYSIS_MODE choice "2" = "claude_cli" -- no key/provider prompts
        # follow, but LLM_MODEL is still prompted (used as the local CLI's
        # --model override), then the sequence continues to MANAGER_ROLE.
        answers = ["G1", "", "", "", "", "", "2", "", "客服主管", "shagalaga", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["ANALYSIS_MODE"] == "claude_cli"
        assert values["ANTHROPIC_API_KEY"] == ""
        assert values["OPENAI_API_KEY"] == ""
        assert values["GEMINI_API_KEY"] == ""
        assert values["LLM_PROVIDER"] == ""
        assert values["LLM_MODEL"] == ""
        assert values["MANAGER_ROLE"] == "客服主管"

    def test_run_claude_cli_mode_preserves_existing_llm_keys(self, tmp_path):
        """claude_cli mode must not silently blank out LLM settings a user
        already configured, so switching back to "llm" later doesn't
        require re-entering everything."""
        env_path = tmp_path / ".env"
        env_path.write_text("OPENAI_API_KEY=sk-existing\nLLM_PROVIDER=openai\n")

        answers = ["", "", "", "", "", "", "2", "", "", "", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["ANALYSIS_MODE"] == "claude_cli"
        assert values["OPENAI_API_KEY"] == "sk-existing"
        assert values["LLM_PROVIDER"] == "openai"

    def test_run_claude_cli_mode_prompts_for_llm_model_override(self, tmp_path):
        """LLM_MODEL is meaningful in claude_cli mode too -- it's passed as
        `--model` to the local claude CLI subprocess."""
        env_path = tmp_path / ".env"

        answers = ["", "", "", "", "", "", "2", "claude-opus-4-8", "", "", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["ANALYSIS_MODE"] == "claude_cli"
        assert values["LLM_MODEL"] == "claude-opus-4-8"

    def test_run_collects_manager_line_user_id(self, tmp_path):
        """MANAGER_LINE_USER_ID is the fast-path override for
        app.services.manager_lookup.resolve_manager_user_id -- prompted
        right after MANAGER_REGISTRATION_SECRET, the last field."""
        env_path = tmp_path / ".env"
        answers = ["G1", "", "", "", "", "", "1", "", "sk-test", "", "3", "1", "業務部經理", "shagalaga", "U123"]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["MANAGER_LINE_USER_ID"] == "U123"

    def test_run_manager_line_user_id_defaults_to_empty(self, tmp_path):
        env_path = tmp_path / ".env"
        answers = ["G1", "", "", "", "", "", "1", "", "sk-test", "", "3", "1", "業務部經理", "shagalaga", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["MANAGER_LINE_USER_ID"] == ""

    def test_run_collects_opensearch_settings(self, tmp_path):
        env_path = tmp_path / ".env"
        answers = ["", "", "", "http://localhost:9200", "admin", "s3cr3t", "1", "", "", "", "", "", "", ""]
        with patch("builtins.input", side_effect=answers):
            values = configure.run(env_path=env_path)

        assert values["OPENSEARCH_URL"] == "http://localhost:9200"
        assert values["OPENSEARCH_USERNAME"] == "admin"
        assert values["OPENSEARCH_PASSWORD"] == "s3cr3t"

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
