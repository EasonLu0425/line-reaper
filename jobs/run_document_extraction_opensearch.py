"""CLI: LLM-tag not-yet-extracted file-ish OpenSearch messages with a
guessed customer name + document-type label.

Mirrors jobs.run_alert_scan_opensearch's CLI shape (argparse, `--dry-run`,
building `OpenSearchClient` from settings, JSON stdout payload). The actual
extraction work delegates to app.services.document_extraction.

`--dry-run` swaps in `_null_llm_call` instead of a real
`llm_backend.build_llm_call` provider -- same "no network call, no cost, no
API key required to smoke-test the CLI" rationale as
jobs.run_alert_scan_opensearch's own `_null_llm_call`. Note this means
`--dry-run`'s LLM-skipping is this *job's* choice of which `llm_call` to
pass in, not something app.services.document_extraction.extract_document_metadata
does internally -- that function only ever gates the OpenSearch write
(`update_doc`) on `dry_run`, per its own docstring.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Optional, Sequence

from app.config import get_settings
from app.opensearch.client import OpenSearchClient
from app.services import document_extraction, llm_backend

logger = logging.getLogger(__name__)


def _null_llm_call(prompt: str) -> str:
    """No-op stand-in for --dry-run: never calls a real LLM provider (no
    network call, no cost, and no ANTHROPIC_API_KEY/OPENAI_API_KEY required
    to smoke-test the CLI), mirroring
    jobs.run_alert_scan_opensearch._null_llm_call's rationale. Always
    reports "couldn't tell" (both fields null) since there is no real
    classification happening.
    """
    return json.dumps({"extracted_customer": None, "extracted_doc_type": None})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LLM-tag not-yet-extracted file-ish OpenSearch messages with a guessed "
        "customer name + document-type label"
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=document_extraction.DEFAULT_MAX_FILES_PER_RUN,
        help="Cap on not-yet-extracted file-ish messages processed per run (oldest first)",
    )
    parser.add_argument(
        "--context-window-ms",
        type=int,
        default=document_extraction.DEFAULT_CONTEXT_WINDOW_MS,
        help="+/- window (in ms) around a file message's own ts to search for nearby same-room "
        "text context",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview: reads real OpenSearch data but never calls a real LLM provider "
        "(uses a null stand-in instead) and never writes extracted_customer/extracted_doc_type",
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

        processed_ids = document_extraction.extract_document_metadata(
            client,
            llm_call,
            dry_run=args.dry_run,
            max_files=args.max_files,
            context_window_ms=args.context_window_ms,
        )

        payload = {
            "dry_run": args.dry_run,
            "max_files": args.max_files,
            "processed_line_message_ids": processed_ids,
        }
        print(json.dumps(payload))
    finally:
        client.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
