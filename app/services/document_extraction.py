"""Document-metadata-extraction service -- LLM-tags file-ish messages
(`message_type` in {file, image, video, audio}) with a guessed customer
name and document-type label, using nearby text messages in the same room
as context (the file message itself is often uninformative on its own,
e.g. `IMG_20260101.jpg`, while someone wrote "附上A公司的報價單" right before
sending it).

Mirrors app.services.opensearch_alerting's per-message error-isolation
style (`logger.exception(...)` + `continue`, one bad message must not abort
the whole run) and its "a failure just leaves the doc unprocessed for the
next scheduled run" simplification -- see that module's docstring for the
rationale (acceptable since ANALYSIS_MODE=claude_cli costs no metered
tokens for this bot's operator, and this task is not time-sensitive).

`dry_run` here only gates the `client.update_doc` write-back, not the LLM
call itself -- matching `opensearch_alerting.scan_and_alert`'s division of
responsibility, where the *caller* decides what `llm_call` to pass in (a
real one, or a no-op `_null_llm_call` stub) rather than this function
special-casing `dry_run` internally for the LLM step. See
jobs.run_document_extraction_opensearch for the concrete `--dry-run` wiring
(it swaps in a null LLM call to avoid API cost during a preview).
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from pydantic import ValidationError

from app.models.document_extraction import ExtractionResult
from app.opensearch.client import OpenSearchClient
from app.repositories import opensearch_messages

logger = logging.getLogger(__name__)

# +/- 24h around the file message's own ts -- wide enough to catch a
# same-day conversation lead-in/follow-up without pulling in unrelated
# context from a different day's chatter.
DEFAULT_CONTEXT_WINDOW_MS = 24 * 60 * 60 * 1000
DEFAULT_MAX_FILES_PER_RUN = 200


def extract_document_metadata(
    client: OpenSearchClient,
    llm_call: Callable[[str], str],
    dry_run: bool = False,
    max_files: int = DEFAULT_MAX_FILES_PER_RUN,
    context_window_ms: int = DEFAULT_CONTEXT_WINDOW_MS,
) -> list[str]:
    """Fetch up to `max_files` not-yet-extracted file-ish message docs (see
    `opensearch_messages.find_unextracted_files`), and for each one, gather
    nearby same-room text messages as context (see
    `opensearch_messages.find_text_context`), ask the LLM to guess a
    customer name and document-type label, and write the result back onto
    the doc's `extracted_customer`/`extracted_doc_type` fields.

    A single message's failure (a malformed/unparseable LLM response, or
    any other exception while processing it) is logged and skipped without
    aborting the run -- that message simply stays unextracted and is
    retried on the next scheduled run, since `find_unextracted_files`'s
    `must_not exists` filter will still pick it up.

    When an extraction succeeds but both fields come back `None` (the LLM
    genuinely couldn't tell), the fields are still written back as explicit
    `null`s rather than left absent. This is deliberate and non-obvious: a
    `null`-valued field still satisfies OpenSearch's `exists` query filter
    (unlike a truly absent field), so writing explicit nulls is what
    prevents the same unhelpful file from being reprocessed by
    `find_unextracted_files` every single run.

    `dry_run`: gates the `client.update_doc` write only. The LLM is still
    called (via whatever `llm_call` the caller passed in) so a dry run is a
    genuine preview of what would be extracted -- see module docstring for
    why this function itself doesn't special-case `dry_run` for the LLM
    step.

    Returns the `line_message_id`s of every file message *attempted* in
    this run (whether or not extraction ultimately succeeded), for the
    caller's JSON payload.
    """
    unextracted = opensearch_messages.find_unextracted_files(client, size=max_files)

    processed_ids: list[str] = []
    for msg in unextracted:
        processed_ids.append(msg["line_message_id"])
        try:
            context_msgs = opensearch_messages.find_text_context(
                client,
                room_id=msg["room_id"],
                around_ts=msg["ts"],
                window_ms=context_window_ms,
            )
            prompt = _build_extraction_prompt(msg, context_msgs)
            raw_response = llm_call(prompt)
            result = ExtractionResult.model_validate(json.loads(raw_response))
        except Exception:
            # Covers json.JSONDecodeError / pydantic.ValidationError /
            # KeyError / TypeError from a malformed LLM response, plus any
            # other per-message failure (e.g. a transient OpenSearch error
            # fetching context) -- a single bad message must not abort the
            # whole run. No retry loop here (unlike BatchClassifier): a
            # failure just leaves the doc unextracted for the next run.
            logger.exception(
                "Failed to extract document metadata for line_message_id=%s; leaving unextracted "
                "for retry on next run",
                msg.get("line_message_id"),
            )
            continue

        if not dry_run:
            client.update_doc(
                msg["_index"],
                msg["_id"],
                {
                    "extracted_customer": result.extracted_customer,
                    "extracted_doc_type": result.extracted_doc_type,
                },
            )

    return processed_ids


def _build_extraction_prompt(file_msg: dict, context_msgs: list[dict]) -> str:
    """Build the single-message extraction prompt: the file's own name/uri
    plus surrounding same-room text messages in chronological order.

    `file_msg["file_name"]` is only populated for `message_type: "file"`
    docs (image/video/audio messages have no `file_name`, only `file_uri`,
    per the index schema) -- falls back to `file_uri` when `file_name` is
    absent/empty.
    """
    file_label = file_msg.get("file_name") or file_msg.get("file_uri") or "(unknown file)"
    context_lines = "\n".join(msg.get("text", "") for msg in context_msgs) or "(no nearby text messages)"

    return (
        "A file-ish message was sent in a company group chat. The file "
        f"itself is: {file_label}\n\n"
        "Here are nearby text messages from the same room, in chronological "
        f"order, that may give context about this file:\n{context_lines}\n\n"
        "Based only on this information, guess a likely customer/company "
        "name and a short document-type label (e.g. \"報價單\", \"合約\", "
        "\"訂單\") for this file. Respond in Traditional Chinese (繁體中文) "
        "for both fields. If you cannot confidently tell either field from "
        "the given context, respond with null for that field -- do NOT "
        "guess or fabricate a customer name or document type when it is "
        "genuinely unclear. Respond with a JSON object only, exactly in "
        'this shape: {"extracted_customer": str|null, "extracted_doc_type": '
        "str|null}."
    )
