"""Unit tests for app.line.events.parse (RED phase -- expected to FAIL)."""

from app.line.events import parse
from app.models.domain import DomainEventType

MESSAGE_EVENT_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "group", "groupId": "G123", "userId": "U123"},
            "replyToken": "reply-token-abc",
            "message": {"id": "M1", "type": "text", "text": "hello world"},
        }
    ]
}

FOLLOW_EVENT_PAYLOAD = {
    "events": [
        {
            "type": "follow",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": "U999"},
            "replyToken": "reply-token-follow",
        }
    ]
}

JOIN_EVENT_PAYLOAD = {
    "events": [
        {
            "type": "join",
            "timestamp": 1719300000000,
            "source": {"type": "group", "groupId": "G777"},
        }
    ]
}

LEAVE_EVENT_PAYLOAD = {
    "events": [
        {
            "type": "leave",
            "timestamp": 1719300000000,
            "source": {"type": "group", "groupId": "G777"},
        }
    ]
}

UNKNOWN_EVENT_PAYLOAD = {
    "events": [
        {
            "type": "postback",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": "U1"},
            "postback": {"data": "action=buy"},
        }
    ]
}


class TestParseEvents:
    def test_parses_message_event(self):
        result = parse(MESSAGE_EVENT_PAYLOAD)

        assert len(result) == 1
        event = result[0]
        assert event.type == DomainEventType.MESSAGE
        assert event.room_id == "G123"
        assert event.user_id == "U123"
        assert event.text == "hello world"
        assert event.ts == 1719300000000

    def test_parses_follow_event(self):
        result = parse(FOLLOW_EVENT_PAYLOAD)

        assert len(result) == 1
        assert result[0].type == DomainEventType.FOLLOW
        assert result[0].user_id == "U999"

    def test_parses_join_event(self):
        result = parse(JOIN_EVENT_PAYLOAD)

        assert result[0].type == DomainEventType.JOIN
        assert result[0].room_id == "G777"

    def test_parses_leave_event(self):
        result = parse(LEAVE_EVENT_PAYLOAD)

        assert result[0].type == DomainEventType.LEAVE
        assert result[0].room_id == "G777"

    def test_unknown_event_type_does_not_raise(self):
        result = parse(UNKNOWN_EVENT_PAYLOAD)

        assert len(result) == 1
        assert result[0].type == DomainEventType.UNKNOWN
        assert result[0].raw == UNKNOWN_EVENT_PAYLOAD["events"][0]

    def test_multiple_events_all_parsed(self):
        payload = {"events": MESSAGE_EVENT_PAYLOAD["events"] + FOLLOW_EVENT_PAYLOAD["events"]}

        result = parse(payload)

        assert len(result) == 2
