"""LINE webhook endpoint.

Verifies the LINE signature, parses the payload into DomainEvents, and
ingests each event. Each event is handled in its own try/except so a
single malformed/unsupported event (e.g. an edge case in a future LINE
event type) cannot 500 the whole batch and trigger LINE's at-least-once
redelivery for events that already ingested successfully.

Must respond in <1s and must NEVER call the LLM classifier directly.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request

from app.config import get_settings
from app.db.engine import get_connection
from app.line import events, signature
from app.line.client import LineClient
from app.models.domain import DomainEvent
from app.services import classifier, ingestion, query

logger = logging.getLogger(__name__)

router = APIRouter()


def _send_reply_background(reply_token: str | None, text: str, channel_access_token: str) -> None:
    """Background task: push a reply via LINE without blocking the webhook.

    Used for the manager-registration confirmation reply. Any failure is
    logged and swallowed -- same rationale as `_run_manager_query` below.
    """
    if not reply_token:
        return
    try:
        LineClient(channel_access_token).reply_text(reply_token, text)
    except Exception:
        logger.exception("Failed to send reply for reply_token=%s", reply_token)


def _run_manager_query(
    event: DomainEvent,
    db_path: str,
    channel_access_token: str,
    anthropic_api_key: str,
) -> None:
    """Background task: answer a manager's 1:1 "what needs attention" query.

    Scheduled via BackgroundTasks so it runs only after the webhook response
    has already been sent (keeping the endpoint itself fast). Replies with
    the raw `build_query_context()` text directly -- no LLM call -- so this
    path works without an ANTHROPIC_API_KEY. `anthropic_api_key` is kept as
    a parameter (unused here) so this can be switched back to an
    LLM-polished answer (via `query.answer_manager_query`) later without
    changing the call site. Any failure here (DB or the LINE reply push) is
    logged and swallowed -- it must never propagate out of a background
    task and crash the process.
    """
    conn = get_connection(db_path)
    try:
        answer = query.build_query_context(conn)
        if event.reply_token:
            LineClient(channel_access_token).reply_text(event.reply_token, answer)
    except Exception:
        logger.exception("Failed to answer manager query for event: %s", event)
    finally:
        conn.close()


@router.post("/webhook")
async def webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_line_signature: str = Header(default=""),
) -> dict[str, str]:
    body = await request.body()
    settings = get_settings()

    if not signature.verify(body, x_line_signature, settings.line_channel_secret):
        raise HTTPException(status_code=400, detail="invalid signature")

    payload = await request.json()
    domain_events = events.parse(payload)

    conn = get_connection(settings.db_path)
    try:
        for event in domain_events:
            try:
                # Registration must be checked before is_manager_query: an
                # unregistered user's registration-secret DM is not yet a
                # manager, so it must not fall through to normal ingestion
                # nor be treated as a query attempt.
                if query.is_manager_registration_attempt(
                    event, conn, settings.manager_registration_secret
                ):
                    query.register_manager(event, conn)
                    background_tasks.add_task(
                        _send_reply_background,
                        event.reply_token,
                        "已註冊為主管，之後可直接私訊查詢待辦事項。",
                        settings.line_channel_access_token,
                    )
                    continue
                if query.is_manager_query(event, conn):
                    background_tasks.add_task(
                        _run_manager_query,
                        event,
                        settings.db_path,
                        settings.line_channel_access_token,
                        settings.anthropic_api_key,
                    )
                    continue
                ingestion.handle(conn, event)
            except Exception:
                # Isolate failures per-event: one bad event must not fail
                # the rest of the batch (and must not turn into a 500 that
                # makes LINE redeliver events that already succeeded).
                #
                # Deliberately log only non-sensitive fields rather than the
                # full `event` (whose default repr includes `event.text`) --
                # for a registration attempt, `text` is the
                # MANAGER_REGISTRATION_SECRET the user just typed, and must
                # never be written to logs in plaintext.
                logger.exception(
                    "Failed to process event: type=%s user_id=%s ts=%s",
                    event.type,
                    event.user_id,
                    event.ts,
                )
    finally:
        conn.close()

    return {"status": "ok"}
