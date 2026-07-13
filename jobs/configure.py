"""Interactive CLI: view/edit .env settings without hand-editing the file.

Run with `uv run python -m jobs.configure`. Reads the current .env (if any),
shows each setting with its current value, and lets you keep it (press
Enter) or type a new one. LLM provider/model choices are presented as a
numbered menu instead of free text -- there is no way to typo a model ID
through this tool -- see app.services.classifier.resolve_llm_provider /
default_llm_call for the resolution logic these values feed into.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values

ENV_PATH = Path(".env")

ANTHROPIC_MODEL_CHOICES = [
    "claude-sonnet-5",
    "claude-opus-4-8",
    "claude-haiku-4-5",
]
OPENAI_MODEL_CHOICES = [
    "gpt-4o-mini",
    "gpt-4o",
]

# Order here is also the order written to .env.
FIELD_ORDER = [
    "LINE_CHANNEL_ID",
    "LINE_CHANNEL_SECRET",
    "LINE_CHANNEL_ACCESS_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "LLM_PROVIDER",
    "LLM_MODEL",
    "MANAGER_ROLE",
    "MANAGER_REGISTRATION_SECRET",
    "DB_PATH",
]

_SECRET_FIELDS = {
    "LINE_CHANNEL_SECRET",
    "LINE_CHANNEL_ACCESS_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "MANAGER_REGISTRATION_SECRET",
}


def _mask(value: str) -> str:
    """Show enough of a secret to recognize it without echoing it in full."""
    if not value:
        return "(empty)"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _prompt_text(label: str, current: str, secret: bool = False) -> str:
    shown = _mask(current) if secret else (current or "(empty)")
    raw = input(f"{label} [{shown}]: ").strip()
    return raw if raw else current


def _prompt_choice(label: str, options: list[str], current: str) -> str:
    """Numbered menu; Enter keeps `current`. `""` renders as a labeled
    "auto-detect" option rather than a blank line.
    """
    print(f"{label}:")
    for i, opt in enumerate(options, start=1):
        display = opt if opt else "(留空 / 自動偵測)"
        marker = " <- 目前" if opt == current else ""
        print(f"  {i}. {display}{marker}")
    print("  Enter = 保留目前值")
    raw = input("> ").strip()
    if not raw:
        return current
    try:
        index = int(raw)
        if 1 <= index <= len(options):
            return options[index - 1]
    except ValueError:
        pass
    print("不是有效選項，保留目前值。")
    return current


def run(env_path: Path = ENV_PATH) -> dict[str, str]:
    """Run the interactive prompt sequence and return the resulting values
    (including any extra keys already present in `.env` that this tool
    doesn't itself manage, so they survive a rewrite).
    """
    existing = dict(dotenv_values(env_path)) if env_path.exists() else {}
    values: dict[str, str] = {key: existing.get(key) or "" for key in FIELD_ORDER}
    extra = {k: v for k, v in existing.items() if k not in FIELD_ORDER and v is not None}

    print("line-reaper 設定精靈 -- Enter 保留目前值，Ctrl+C 隨時取消\n")

    values["LINE_CHANNEL_ID"] = _prompt_text("LINE_CHANNEL_ID", values["LINE_CHANNEL_ID"])
    values["LINE_CHANNEL_SECRET"] = _prompt_text(
        "LINE_CHANNEL_SECRET", values["LINE_CHANNEL_SECRET"], secret=True
    )
    values["LINE_CHANNEL_ACCESS_TOKEN"] = _prompt_text(
        "LINE_CHANNEL_ACCESS_TOKEN", values["LINE_CHANNEL_ACCESS_TOKEN"], secret=True
    )
    values["ANTHROPIC_API_KEY"] = _prompt_text(
        "ANTHROPIC_API_KEY (留空 = 不用Claude)", values["ANTHROPIC_API_KEY"], secret=True
    )
    values["OPENAI_API_KEY"] = _prompt_text(
        "OPENAI_API_KEY (留空 = 不用OpenAI)", values["OPENAI_API_KEY"], secret=True
    )

    provider = _prompt_choice(
        "\nLLM_PROVIDER",
        ["", "anthropic", "openai"],
        values["LLM_PROVIDER"],
    )
    values["LLM_PROVIDER"] = provider

    if provider == "anthropic":
        values["LLM_MODEL"] = _prompt_choice(
            "\nLLM_MODEL (Anthropic)", ANTHROPIC_MODEL_CHOICES, values["LLM_MODEL"]
        )
    elif provider == "openai":
        values["LLM_MODEL"] = _prompt_choice(
            "\nLLM_MODEL (OpenAI)", OPENAI_MODEL_CHOICES, values["LLM_MODEL"]
        )
    else:
        print(
            "\nLLM_PROVIDER 留空(自動偵測)時無法確定用哪一家的model清單，"
            "LLM_MODEL 保留原值不變 -- 之後選定廠商後可重跑此精靈再設。"
        )

    values["MANAGER_ROLE"] = _prompt_text(
        "\nMANAGER_ROLE (你的職位角色，例如「業務部經理」「IT維運主管」"
        "「人資主管」，留空 = 用通用判斷標準，不特別針對任何部門)",
        values["MANAGER_ROLE"],
    )

    values["MANAGER_REGISTRATION_SECRET"] = _prompt_text(
        "\nMANAGER_REGISTRATION_SECRET (留空 = 停用主管註冊)",
        values["MANAGER_REGISTRATION_SECRET"],
        secret=True,
    )
    values["DB_PATH"] = _prompt_text(
        "DB_PATH (留空 = 預設 line_reaper.db)", values["DB_PATH"]
    )

    return {**values, **extra}


def write_env(values: dict[str, str], env_path: Path = ENV_PATH) -> None:
    lines = [f"{key}={values.get(key, '')}" for key in FIELD_ORDER]
    extra_keys = [k for k in values if k not in FIELD_ORDER]
    lines.extend(f"{key}={values[key]}" for key in extra_keys)
    env_path.write_text("\n".join(lines) + "\n")


def _print_summary(values: dict[str, str]) -> None:
    print("\n即將寫入 .env:")
    for key in FIELD_ORDER:
        value = values.get(key, "")
        shown = _mask(value) if key in _SECRET_FIELDS else (value or "(empty)")
        print(f"  {key} = {shown}")


def main(argv: Optional[list[str]] = None) -> int:
    try:
        values = run()
    except KeyboardInterrupt:
        print("\n取消，未寫入任何變更。")
        return 1

    _print_summary(values)

    confirm = input("\n確認寫入？ [y/N]: ").strip().lower()
    if confirm != "y":
        print("取消，未寫入任何變更。")
        return 1

    write_env(values)
    print(f"已寫入 {ENV_PATH}。記得重啟 server / cron job 讓新設定生效。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
