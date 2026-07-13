"""CLI: scan the recent window for action items and alert the manager.

Argument parsing/wiring is real; the actual scan work delegates to
app.services.alerting.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from typing import Optional, Sequence

from app.config import get_settings
from app.db.engine import get_connection
from app.services import alerting
from app.services.classifier import BatchClassifier, default_llm_call
from app.services.notifier import build_notifier

logger = logging.getLogger(__name__)

_BATCH_PROMPT_MESSAGE_ID_RE = re.compile(r"\[message_id=(\d+)\]")


def _null_llm_call(prompt: str) -> str:
    """No-op stand-in for --dry-run: never calls a real LLM provider (no
    network call, no cost, and no ANTHROPIC_API_KEY/OPENAI_API_KEY required
    to smoke-test the CLI), mirroring jobs.run_daily_summary's dry-run
    behavior.

    Parses the `message_id`s tagged into the prompt by
    `app.services.alerting._build_batch_prompt` and echoes back an
    all-"not an action item" verdict for exactly those ids, so
    `BatchClassifier.classify_batch`'s message_id-coverage check still
    passes during a dry run.
    """
    message_ids = [int(m) for m in _BATCH_PROMPT_MESSAGE_ID_RE.findall(prompt)]
    return json.dumps(
        [
            {"message_id": message_id, "is_action_item": False, "description": None, "confidence": 0.0}
            for message_id in message_ids
        ]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scan not-yet-classified messages for action items and alert manager")
    parser.add_argument(
        "--max-batch-size",
        type=int,
        default=alerting.DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN,
        help="Cap on unclassified messages processed per room per scan (oldest first); "
        "protects against one huge LLM call after a long outage",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview: reads the real DB but never calls the LLM or pushes to LINE",
    )
    parser.add_argument("--db-path", default=None, help="Override DB path")
    return parser


def _open_connection(db_path: Optional[str]) -> sqlite3.Connection:
    """Always opens the real `db_path` (or the configured default).

    --dry-run does *not* change which DB is opened -- it only means the
    LLM and LINE push are skipped (see `main`) so a dry run can be used as
    a genuine pre-flight preview against real data, not a disconnected
    throwaway.
    """
    settings = get_settings()
    return get_connection(db_path or settings.db_path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()

    conn = _open_connection(args.db_path)
    try:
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
        classifier = BatchClassifier(llm_call=llm_call)
        notifier = build_notifier(conn, settings, dry_run=args.dry_run)

        result_ids = alerting.scan_and_alert(
            conn,
            classifier=classifier,
            notifier=notifier,
            dry_run=args.dry_run,
            max_messages_per_room=args.max_batch_size,
            manager_role=settings.manager_role,
        )

        if args.dry_run:
            logger.info(
                "Dry-run alert scan complete: %d candidate message(s) previewed, nothing persisted/pushed",
                len(result_ids),
            )
            payload = {
                "dry_run": True,
                "max_batch_size": args.max_batch_size,
                "notified_action_item_ids": [],
                "preview_candidate_message_ids": result_ids,
            }
        else:
            payload = {
                "dry_run": False,
                "max_batch_size": args.max_batch_size,
                "notified_action_item_ids": result_ids,
                "preview_candidate_message_ids": [],
            }
        print(json.dumps(payload))
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
