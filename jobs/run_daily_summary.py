"""CLI: generate daily room summaries and push them to the manager.

Argument parsing/wiring is real; summarization delegates to
app.services.summarizer and manager notification delegates to
app.services.notifier.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from app.config import get_settings
from app.db.engine import get_connection
from app.repositories import rooms
from app.services import summarizer
from app.services.classifier import default_llm_call
from app.services.notifier import build_notifier

logger = logging.getLogger(__name__)


def _null_llm_call(prompt: str) -> str:
    """No-op stand-in for --dry-run: never calls a real LLM provider (no
    network call, no cost, and no ANTHROPIC_API_KEY/OPENAI_API_KEY required
    to smoke-test the CLI).
    """
    return "[dry-run] summary generation skipped"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate and push daily room summaries")
    parser.add_argument("--date", required=True, help="Target date, YYYY-MM-DD")
    parser.add_argument("--rooms", nargs="*", default=None, help="Optional room id filter")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview: reads the real DB but never calls the LLM, "
        "never pushes to LINE, and never persists the generated summaries",
    )
    parser.add_argument("--db-path", default=None, help="Override DB path")
    return parser


def _day_window_ms(date_str: str) -> tuple[int, int]:
    """Return [start, end) epoch-ms bounds for the UTC calendar day `date_str`."""
    day_start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)
    return int(day_start.timestamp() * 1000), int(day_end.timestamp() * 1000) - 1


def _open_connection(db_path: Optional[str]) -> sqlite3.Connection:
    """Always opens the real `db_path` (or the configured default).

    --dry-run does *not* change which DB is opened -- it only means the
    LLM/LINE push are skipped and generated summaries are not persisted
    (see `main`), so a dry run can be used as a genuine pre-flight preview
    against real data rather than a disconnected throwaway.
    """
    settings = get_settings()
    return get_connection(db_path or settings.db_path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    start, end = _day_window_ms(args.date)

    conn = _open_connection(args.db_path)
    try:
        room_ids = args.rooms if args.rooms else rooms.list_active_room_ids(conn)
        llm_call = (
            _null_llm_call
            if args.dry_run
            else default_llm_call(
                anthropic_api_key=settings.anthropic_api_key,
                openai_api_key=settings.openai_api_key,
                provider=settings.llm_provider,
                model=settings.llm_model or None,
            )
        )

        room_summaries = [
            {
                "room_id": room_id,
                "summary": summarizer.summarize_room(
                    conn, room_id, start, end, llm_call, persist=not args.dry_run
                ),
            }
            for room_id in room_ids
        ]

        pushed = False
        push_error: Optional[str] = None

        if args.dry_run:
            logger.info(
                "Dry-run daily summary complete: %d room(s) previewed, nothing persisted/pushed",
                len(room_summaries),
            )
        else:
            notifier = build_notifier(conn, settings, dry_run=False)
            try:
                notifier.notify_daily_summary(args.date, room_summaries)
                pushed = True
            except Exception as exc:
                # Do not let a push failure (e.g. no manager registered yet)
                # crash the job -- the summaries are already computed/
                # persisted; surface the failure loudly via logs + payload
                # instead of silently pretending the push succeeded.
                logger.exception("Failed to push daily summary to manager")
                push_error = str(exc)

        payload = {
            "dry_run": args.dry_run,
            "date": args.date,
            "rooms_processed": len(room_summaries),
            "summaries": room_summaries,
            "pushed": pushed,
            "push_error": push_error,
        }
        print(json.dumps(payload, ensure_ascii=False))
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
