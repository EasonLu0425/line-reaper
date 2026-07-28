"""CLI: scan not-yet-classified OpenSearch messages for action items and
alert the manager.

OpenSearch counterpart of jobs.run_alert_scan (the legacy SQLite path, kept
as-is and unmodified pending a later decommission step -- ingestion no
longer writes to SQLite once the n8n workflow takes over, so that job now
only operates on frozen/stale data). This job is the real, currently-live
path: message ingestion happens via n8n directly into OpenSearch, and this
job reads from there instead.

Argument parsing/wiring is real; the actual scan work delegates to
app.services.opensearch_alerting.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from typing import Optional, Sequence

from app.config import get_settings
from app.line.client import LineClient
from app.opensearch.client import OpenSearchClient
from app.services import llm_backend, manager_lookup, opensearch_alerting
from app.services.classifier import BatchClassifier
from app.services.notifier import NoManagerNotifier, Notifier, NullNotifier

logger = logging.getLogger(__name__)

_BATCH_PROMPT_MESSAGE_ID_RE = re.compile(r"\[message_id=(\d+)\]")
_JSON_MESSAGE_ID_RE = re.compile(r'"message_id":\s*(\d+)')


def _null_llm_call(prompt: str) -> str:
    """No-op stand-in for --dry-run: never calls a real LLM provider (no
    network call, no cost, and no ANTHROPIC_API_KEY/OPENAI_API_KEY required
    to smoke-test the CLI), mirroring jobs.run_alert_scan's dry-run
    behavior.

    `scan_and_alert` picks the prompt format based on `analysis_mode` (see
    app.services.opensearch_alerting.scan_and_alert) -- "llm" mode tags ids
    as `[message_id=123]` (app.services.opensearch_alerting._build_batch_prompt),
    "claude_cli" mode embeds them as `"message_id": 123` inside a JSON
    payload (app.services.opensearch_alerting._build_claude_cli_invocation).
    Dry-run must extract the expected ids from whichever format was
    actually built, regardless of ANALYSIS_MODE, or a claude_cli-mode dry
    run would silently find zero ids and every room would get skipped.
    """
    message_ids = [int(m) for m in _BATCH_PROMPT_MESSAGE_ID_RE.findall(prompt)]
    if not message_ids:
        message_ids = [int(m) for m in _JSON_MESSAGE_ID_RE.findall(prompt)]
    return json.dumps(
        [
            {"message_id": message_id, "is_action_item": False, "description": None, "confidence": 0.0}
            for message_id in message_ids
        ]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan not-yet-classified OpenSearch messages for action items and alert manager"
    )
    parser.add_argument(
        "--max-batch-size",
        type=int,
        default=opensearch_alerting.DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN,
        help="Cap on unclassified messages processed per room per scan (oldest first); "
        "protects against one huge LLM call after a long outage",
    )
    parser.add_argument(
        "--fetch-size",
        type=int,
        default=opensearch_alerting.DEFAULT_FETCH_SIZE,
        help="Global cap (across all rooms combined) on unclassified messages fetched from "
        "OpenSearch per scan -- see app.services.opensearch_alerting.DEFAULT_FETCH_SIZE for "
        "why this is a global, not per-room, cap",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview: reads real OpenSearch data but never calls the LLM, "
        "resolves no manager, and never pushes to LINE or marks anything classified",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()

    client = OpenSearchClient(
        settings.opensearch_url, settings.opensearch_username, settings.opensearch_password
    )
    try:
        llm_call = _null_llm_call if args.dry_run else llm_backend.build_llm_call(settings)
        classifier = BatchClassifier(llm_call=llm_call)

        manager_id = None if args.dry_run else manager_lookup.resolve_manager_user_id(client, settings)

        if args.dry_run:
            notifier = NullNotifier()
        elif manager_id:
            notifier = Notifier(LineClient(settings.line_channel_access_token), manager_id)
        else:
            logger.error(
                "No manager LINE user_id resolved (MANAGER_LINE_USER_ID unset and no matching "
                "1:1 DM found); notifications cannot be pushed"
            )
            notifier = NoManagerNotifier()

        result_ids = opensearch_alerting.scan_and_alert(
            client,
            classifier,
            notifier,
            dry_run=args.dry_run,
            max_messages_per_room=args.max_batch_size,
            manager_role=settings.manager_role,
            fetch_size=args.fetch_size,
            analysis_mode=settings.analysis_mode,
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
        client.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
