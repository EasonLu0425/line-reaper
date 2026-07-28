"""Application settings, loaded from environment variables / .env file.

Plain configuration plumbing (not business logic) -- implemented for real so
the OpenSearch-based cron jobs and tests can boot.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    line_channel_id: str = ""
    line_channel_secret: str = ""
    line_channel_access_token: str = ""
    # "llm" (default) -- jobs.run_alert_scan_opensearch / jobs.run_daily_summary_opensearch
    # judge action items / generate summaries via a hosted LLM API. "claude_cli"
    # -- the exact same BatchClassifier/summarizer pipeline runs, but
    # app.services.llm_backend.build_llm_call swaps in a local `claude`
    # CLI subprocess (`claude -p ... --output-format json`, see
    # app.services.claude_cli) instead of a hosted API call -- no API key
    # needed, consumes Claude subscription/CLI usage instead. Same cron
    # schedule as "llm" mode either way -- see jobs.configure.ANALYSIS_MODE_CHOICES.
    analysis_mode: str = "llm"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    gemini_api_key: str = ""
    # Explicit LLM provider override: "anthropic", "openai", or "gemini".
    # Empty (default) means auto-detect from whichever API key is set --
    # see app.services.classifier.resolve_llm_provider.
    llm_provider: str = ""
    # Explicit model override for whichever provider is resolved (e.g.
    # "claude-opus-4-8", "gpt-4o", or "gemini-2.5-pro"). Empty (default)
    # means use app.services.classifier.DEFAULT_ANTHROPIC_MODEL /
    # DEFAULT_OPENAI_MODEL / DEFAULT_GEMINI_MODEL -- see jobs.configure
    # for a menu-driven way to set this without risking a typo.
    llm_model: str = ""
    # Free-text role/department description (e.g. "業務部經理", "IT維運主管")
    # injected into the alerting batch-classification prompt so "needs
    # follow-up" is judged for that role instead of a fixed IT-flavored
    # example -- see app.services.opensearch_alerting._build_batch_prompt.
    # Empty (default) falls back to a department-neutral prompt.
    manager_role: str = ""
    # Shared secret a 1:1 DM must contain verbatim to be recognized as the
    # manager (see app.services.manager_lookup.find_registered_manager_user_id).
    # Empty by default -- manager discovery is disabled until an operator
    # sets this, since FOLLOW (adding the bot as a friend) is a public,
    # unauthenticated action anyone can take and must never by itself grant
    # manager access.
    manager_registration_secret: str = ""
    # Base URL of the OpenSearch cluster that the n8n ingestion workflow
    # writes messages into (e.g. "http://localhost:9200") -- used by
    # app.opensearch.client.OpenSearchClient. Empty by default until an
    # operator points this at a real cluster.
    opensearch_url: str = ""
    # HTTP Basic auth credentials for the OpenSearch cluster above. Both
    # empty (default) means no auth header is sent -- see
    # app.opensearch.client.OpenSearchClient.__init__.
    opensearch_username: str = ""
    opensearch_password: str = ""
    # Optional fast-path override for
    # app.services.manager_lookup.resolve_manager_user_id: when set, this
    # LINE user_id is used directly and no OpenSearch query is issued at
    # all. Empty by default, in which case the manager's LINE user_id is
    # instead discovered live from OpenSearch on every job run (no
    # persistence) by matching manager_registration_secret against 1:1 DM
    # message text -- see app.services.manager_lookup for why this is a
    # deliberate no-persistence design.
    manager_line_user_id: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
