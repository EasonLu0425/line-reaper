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
GEMINI_MODEL_CHOICES = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
]

# Order here is also the order written to .env.
FIELD_ORDER = [
    "LINE_CHANNEL_ID",
    "LINE_CHANNEL_SECRET",
    "LINE_CHANNEL_ACCESS_TOKEN",
    "ANALYSIS_MODE",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "LLM_PROVIDER",
    "LLM_MODEL",
    "MANAGER_ROLE",
    "MANAGER_REGISTRATION_SECRET",
    "MANAGER_LINE_USER_ID",
    "OPENSEARCH_URL",
    "OPENSEARCH_USERNAME",
    "OPENSEARCH_PASSWORD",
]

# "llm"        -- app.services.llm_backend.build_llm_call calls out to a
#                 hosted LLM API (OpenAI/Anthropic/Gemini, per LLM_PROVIDER)
#                 to judge action items / generate summaries.
# "claude_cli" -- same BatchClassifier/summarizer pipeline, but
#                 build_llm_call swaps in a local `claude` CLI subprocess
#                 instead -- no hosted API key needed, consumes Claude
#                 subscription/CLI usage instead. LLM_MODEL (if set) is
#                 passed through as `--model` to the CLI.
ANALYSIS_MODE_CHOICES = ["llm", "claude_cli"]

_SECRET_FIELDS = {
    "LINE_CHANNEL_SECRET",
    "LINE_CHANNEL_ACCESS_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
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

    values["OPENSEARCH_URL"] = _prompt_text(
        "\nOPENSEARCH_URL (例如 http://localhost:9200 -- n8n寫訊息、"
        "run_*_opensearch job讀訊息用的OpenSearch cluster網址，"
        "沒有這個排程job會直接連線失敗)",
        values["OPENSEARCH_URL"],
    )
    values["OPENSEARCH_USERNAME"] = _prompt_text(
        "OPENSEARCH_USERNAME (留空 = 不用Basic Auth)", values["OPENSEARCH_USERNAME"]
    )
    values["OPENSEARCH_PASSWORD"] = _prompt_text(
        "OPENSEARCH_PASSWORD (留空 = 不用Basic Auth)",
        values["OPENSEARCH_PASSWORD"],
        secret=True,
    )

    values["ANALYSIS_MODE"] = _prompt_choice(
        "\nANALYSIS_MODE (待辦事項判斷方式 -- llm: 呼叫OpenAI/Anthropic/Gemini API "
        "判斷；claude_cli: 不用付費API，改由本機已登入的 `claude` CLI subprocess "
        "判斷，排程/流程完全相同，只是換一顆大腦)",
        ANALYSIS_MODE_CHOICES,
        values["ANALYSIS_MODE"] or "llm",
    )

    if values["ANALYSIS_MODE"] == "claude_cli":
        print(
            "\nANALYSIS_MODE=claude_cli -- 略過LLM API金鑰/廠商設定"
            "（沿用目前值，不會被清空）。"
        )
        values["LLM_MODEL"] = _prompt_text(
            "\nLLM_MODEL (可選，覆寫本機 claude CLI 使用的 model；留空 = 用 CLI 自己的預設)",
            values["LLM_MODEL"],
        )
    else:
        values["ANTHROPIC_API_KEY"] = _prompt_text(
            "ANTHROPIC_API_KEY (留空 = 不用Claude)", values["ANTHROPIC_API_KEY"], secret=True
        )
        values["OPENAI_API_KEY"] = _prompt_text(
            "OPENAI_API_KEY (留空 = 不用OpenAI)", values["OPENAI_API_KEY"], secret=True
        )
        values["GEMINI_API_KEY"] = _prompt_text(
            "GEMINI_API_KEY (留空 = 不用Gemini)", values["GEMINI_API_KEY"], secret=True
        )

        provider = _prompt_choice(
            "\nLLM_PROVIDER",
            ["", "anthropic", "openai", "gemini"],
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
        elif provider == "gemini":
            values["LLM_MODEL"] = _prompt_choice(
                "\nLLM_MODEL (Gemini)", GEMINI_MODEL_CHOICES, values["LLM_MODEL"]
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
    values["MANAGER_LINE_USER_ID"] = _prompt_text(
        "\nMANAGER_LINE_USER_ID (留空 = 用本機 .line_reaper_state.json 快取"
        "（第一次自動去OpenSearch比對 MANAGER_REGISTRATION_SECRET 找到後"
        "會寫入快取，之後排程直接讀快取、不會每次都查）；填了就直接用、"
        "優先權最高)",
        values["MANAGER_LINE_USER_ID"],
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
    print(f"已寫入 {ENV_PATH}。不用重啟任何東西——排程job每次都是全新啟動的process，下一次cron觸發就會讀到新設定。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
