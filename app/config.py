"""Application settings, loaded from environment variables / .env file.

Plain configuration plumbing (not business logic) -- implemented for real so
the FastAPI app and tests can boot.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    line_channel_id: str = ""
    line_channel_secret: str = ""
    line_channel_access_token: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    # Explicit LLM provider override: "anthropic" or "openai". Empty (default)
    # means auto-detect from whichever API key is set -- see
    # app.services.classifier.resolve_llm_provider.
    llm_provider: str = ""
    # Explicit model override for whichever provider is resolved (e.g.
    # "claude-opus-4-8" or "gpt-4o"). Empty (default) means use
    # app.services.classifier.DEFAULT_ANTHROPIC_MODEL /
    # DEFAULT_OPENAI_MODEL -- see jobs.configure for a menu-driven way to
    # set this without risking a typo.
    llm_model: str = ""
    # Free-text role/department description (e.g. "業務部經理", "IT維運主管")
    # injected into the alerting batch-classification prompt so "needs
    # follow-up" is judged for that role instead of a fixed IT-flavored
    # example -- see app.services.alerting._build_batch_prompt. Empty
    # (default) falls back to a department-neutral prompt.
    manager_role: str = ""
    db_path: str = "line_reaper.db"
    # Shared secret a 1:1 DM must contain verbatim to self-register as a
    # manager (see app.services.query.is_manager_registration_attempt).
    # Empty by default -- registration is disabled until an operator sets
    # this, since FOLLOW (adding the bot as a friend) is a public,
    # unauthenticated action anyone can take and must never by itself grant
    # manager access to the query feature.
    manager_registration_secret: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
