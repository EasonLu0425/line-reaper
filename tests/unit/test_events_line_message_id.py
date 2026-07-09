"""Unit tests for app.line.events.parse extracting `line_message_id`.

Added per code review: message dedup (idempotent insert on redelivery)
relies on `DomainEvent.line_message_id` being populated from the LINE
message's own `id` field.
"""

from app.line.events import parse


class TestParseLineMessageId:
    def test_message_event_captures_line_message_id(self):
        payload = {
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

        result = parse(payload)

        assert result[0].line_message_id == "M1"

    def test_non_message_event_has_no_line_message_id(self):
        payload = {
            "events": [
                {
                    "type": "follow",
                    "timestamp": 1719300000000,
                    "source": {"type": "user", "userId": "U999"},
                }
            ]
        }

        result = parse(payload)

        assert result[0].line_message_id is None
