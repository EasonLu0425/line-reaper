"""Manager 1:1 query service: real-time "what needs attention" lookups.

Handles a manager DMing the bot something like "目前有什麼要處理的" -- instead
of waiting for the passive daily-summary/alert push, this looks up the
current open action items + latest summaries and asks the LLM to compose a
natural-language answer that gets sent back via LineClient.reply_text on
the same reply_token.

Reuses existing abstractions rather than inventing new ones:
- app.repositories.action_items.find_by_status(conn, "open") for the open
  action items (needs a room-name lookup joined in, since it does not
  carry the room's display name itself).
- app.repositories.summaries.find_by_room(conn, room_id) for the latest
  per-room summary.
- app.repositories.manager.get_manager_profile(conn, line_user_id) to gate
  the query trigger to registered managers only.
- The same `llm_call: Callable[[str], str]` shape as
  app.services.classifier.Classifier / app.services.summarizer.summarize_room
  (free-form text answer, no Pydantic schema validation needed here --
  see app.services.summarizer for the precedent).

RED phase: every function below is a stub (raises NotImplementedError) --
see tests/unit/test_query.py and
tests/integration/test_webhook_manager_query.py for the behavior contract
this module must satisfy.
"""

from __future__ import annotations

import hmac
import sqlite3
from typing import Callable

from app.models.domain import DomainEvent, DomainEventType
from app.repositories import action_items, manager, rooms, summaries
from app.services.ingestion import _resolve_room_id


def is_manager_registration_attempt(
    event: DomainEvent, conn: sqlite3.Connection, secret: str
) -> bool:
    """Return True iff `event` is a 1:1 DM MESSAGE whose text is exactly the
    shared manager-registration secret, sent by a user not yet registered
    as a manager.

    This is the ONLY path that may grant manager_profile status. FOLLOW
    ("add as friend") must never auto-register a manager (see the SECURITY
    note in app.services.ingestion) -- registration instead requires
    proving knowledge of `secret` over a 1:1 DM, checked here with
    `hmac.compare_digest` for constant-time comparison (same pattern as
    app.line.signature.verify) so response timing cannot be used to guess
    the secret character-by-character.

    Fails closed: an empty/unset `secret` (the default -- see
    app.config.Settings.manager_registration_secret) always returns False,
    so registration is disabled until an operator explicitly configures a
    secret.

    Callers MUST check this before `is_manager_query` -- otherwise an
    unregistered user's registration-secret DM would fall through to the
    normal ingestion path (or be silently ignored) instead of registering.
    """
    if event.type != DomainEventType.MESSAGE:
        return False

    if not secret:
        return False

    if event.user_id is None:
        return False

    resolved_room_id = _resolve_room_id(event)
    if resolved_room_id != f"user:{event.user_id}":
        return False

    if manager.get_manager_profile(conn, event.user_id) is not None:
        return False

    if event.text is None:
        return False

    # hmac.compare_digest only supports ASCII `str` (or bytes-like)
    # operands -- the query trigger text/secret may contain non-ASCII
    # (e.g. Chinese) characters, so compare as UTF-8 bytes instead.
    return hmac.compare_digest(event.text.encode("utf-8"), secret.encode("utf-8"))


def register_manager(event: DomainEvent, conn: sqlite3.Connection) -> None:
    """Register `event.user_id` as a manager profile.

    Callers are responsible for only invoking this after
    `is_manager_registration_attempt(event, conn, secret)` has returned
    True -- this function performs no further authorization checks itself.
    """
    manager.upsert_manager_profile(
        conn,
        line_user_id=event.user_id,
        display_name=event.user_name,
        registered_at=event.ts,
    )


def is_manager_query(event: DomainEvent, conn: sqlite3.Connection) -> bool:
    """Return True iff `event` is a 1:1 DM MESSAGE from a registered manager.

    Conditions (all required):
    - event.type == DomainEventType.MESSAGE
    - the event resolves to the synthetic 1:1 room ("user:{user_id}"),
      i.e. it carries no group/room id of its own (mirrors
      app.services.ingestion._resolve_room_id's synthetic-room logic --
      reuse that instead of re-deriving the "is this a 1:1 DM" rule here)
    - event.user_id is a registered manager
      (app.repositories.manager.get_manager_profile(conn, event.user_id) is
      not None)

    A message from an unregistered user, or any message inside a
    group/room chat (even one sent by a registered manager), returns
    False -- these fall through to the existing ingestion.handle() path
    unchanged.
    """
    if event.type != DomainEventType.MESSAGE:
        return False

    if event.user_id is None:
        return False

    resolved_room_id = _resolve_room_id(event)
    if resolved_room_id != f"user:{event.user_id}":
        return False

    return manager.get_manager_profile(conn, event.user_id) is not None


def build_query_context(conn: sqlite3.Connection) -> str:
    """Assemble the free-form text context handed to the LLM.

    Includes every open action item (joined with its room's display name)
    plus the latest available summary/summaries, so the LLM answers only
    from real data. When there are zero open action items, the context
    must still explicitly state that there is nothing pending (must never
    return an empty string -- an empty context risks the LLM fabricating
    an answer).

    TODO: this has no manager/room scoping parameter and returns EVERY
    room's open action items + summaries unconditionally. That is
    acceptable for the current single-manager design, but once multiple
    managers can register, this must be revisited so managers cannot see
    each other's rooms' data -- data isolation is not implemented yet.
    """
    sections: list[str] = []

    open_items = action_items.find_by_status(conn, "open")
    if open_items:
        item_lines = ["開放中的待辦事項:"]
        for item in open_items:
            room = rooms.get_room(conn, item["room_id"])
            room_name = room["name"] if room and room["name"] else item["room_id"]
            item_lines.append(f"- [{room_name}] {item['description']}")
        sections.append("\n".join(item_lines))
    else:
        sections.append("目前沒有待處理事項。")

    summary_lines: list[str] = []
    for room_id in rooms.list_active_room_ids(conn):
        room_summaries = summaries.find_by_room(conn, room_id)
        if not room_summaries:
            continue
        latest_summary = room_summaries[-1]
        room = rooms.get_room(conn, room_id)
        room_name = room["name"] if room and room["name"] else room_id
        summary_lines.append(f"- [{room_name}] {latest_summary['summary_text']}")

    if summary_lines:
        sections.append("\n".join(["最新摘要:"] + summary_lines))

    return "\n\n".join(sections)


def answer_manager_query(context: str, llm_call: Callable[[str], str]) -> str:
    """Compose a "summarize what the manager needs to handle" prompt around
    `context`, call `llm_call(prompt)`, and return its raw text output.

    No schema validation is applied to the LLM's response (same rationale
    as app.services.summarizer.summarize_room: this is a natural-language
    answer, not structured data) -- callers that need failure isolation
    (e.g. the webhook background task) are responsible for catching
    exceptions raised by `llm_call` here.
    """
    prompt = (
        "你是協助主管掌握團隊現況的助理。以下是目前系統中真實的待辦事項與摘要資料，"
        "請只根據這些資料回答，不要編造任何未列出的事項：\n\n"
        f"{context}\n\n"
        "請用簡潔的繁體中文回答主管「目前有什麼需要處理的？」這個問題。"
    )
    return llm_call(prompt)
