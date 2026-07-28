"""CLI: generate daily room summaries from OpenSearch and push them to the
manager.

OpenSearch counterpart of jobs.run_daily_summary (the legacy SQLite path,
kept as-is and unmodified pending a later decommission step -- ingestion no
longer writes to SQLite once the n8n workflow takes over, so that job now
only operates on frozen/stale data). This job is the real, currently-live
path: message ingestion happens via n8n directly into OpenSearch, and this
job reads from there instead, mirroring jobs.run_alert_scan_opensearch's
OpenSearch-wiring pattern (OpenSearchClient construction, manager
resolution, notifier construction).

Argument parsing/wiring is real; summarization delegates to
app.services.opensearch_summarizer and manager notification delegates to
app.services.notifier.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from app.config import get_settings
from app.line.client import LineClient
from app.opensearch.client import OpenSearchClient
from app.repositories import opensearch_rooms
from app.services import llm_backend, manager_lookup, opensearch_summarizer
from app.services.notifier import NoManagerNotifier, Notifier, NullNotifier

logger = logging.getLogger(__name__)


def _null_llm_call(prompt: str) -> str:
    """No-op stand-in for --dry-run: never calls a real LLM provider (no
    network call, no cost, and no ANTHROPIC_API_KEY/OPENAI_API_KEY required
    to smoke-test the CLI), mirroring jobs.run_daily_summary's dry-run
    behavior. Small intentional duplication rather than a cross-import
    between the two job files -- see jobs.run_alert_scan_opensearch for the
    same rationale.
    """
    return "[dry-run] summary generation skipped"


def _day_window_ms(date_str: str) -> tuple[int, int]:
    """Return [start, end) epoch-ms bounds for the UTC calendar day `date_str`."""
    day_start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)
    return int(day_start.timestamp() * 1000), int(day_end.timestamp() * 1000) - 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate and push daily room summaries from OpenSearch"
    )
    parser.add_argument("--date", required=True, help="Target date, YYYY-MM-DD")
    parser.add_argument("--rooms", nargs="*", default=None, help="Optional room id filter")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview: reads real OpenSearch data but never calls the LLM, "
        "resolves no manager, and never pushes to LINE or persists the generated summaries",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    start, end = _day_window_ms(args.date)

    client = OpenSearchClient(
        settings.opensearch_url, settings.opensearch_username, settings.opensearch_password
    )
    try:
        room_ids = args.rooms if args.rooms else opensearch_rooms.list_active_room_ids(client)
        llm_call = _null_llm_call if args.dry_run else llm_backend.build_llm_call(settings)

        # No separate "rooms" table exists in OpenSearch (see
        # app.repositories.opensearch_rooms) -- get_room_name resolves the
        # display name from the most recent message carrying one instead.
        # One extra lightweight query per room per run; fine at this bot's
        # scale (a handful of monitored rooms, once a day).
        room_summaries = []
        for room_id in room_ids:
            room_name = opensearch_rooms.get_room_name(client, room_id)
            room_summaries.append(
                {
                    "room_id": room_id,
                    "room_name": room_name,
                    "summary": opensearch_summarizer.summarize_room(
                        client,
                        room_id,
                        start,
                        end,
                        llm_call,
                        persist=not args.dry_run,
                        room_name=room_name,
                    ),
                }
            )

        pushed = False
        push_error: Optional[str] = None

        if args.dry_run:
            logger.info(
                "Dry-run daily summary complete: %d room(s) previewed, nothing persisted/pushed",
                len(room_summaries),
            )
            notifier = NullNotifier()
        else:
            manager_id = manager_lookup.resolve_manager_user_id(client, settings)
            if manager_id:
                notifier = Notifier(LineClient(settings.line_channel_access_token), manager_id)
            else:
                logger.error(
                    "No manager LINE user_id resolved (MANAGER_LINE_USER_ID unset and no matching "
                    "1:1 DM found); notifications cannot be pushed"
                )
                notifier = NoManagerNotifier()

            try:
                notifier.notify_daily_summary(args.date, room_summaries)
                pushed = True
            except Exception as exc:
                # Do not let a push failure (e.g. no manager resolved yet)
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
        client.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
