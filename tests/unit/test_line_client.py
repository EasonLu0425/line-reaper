"""Unit tests for app.line.client.LineClient.

Added to close a coverage gap: client.py had no direct test (per its own
docstring). The underlying linebot.v3.messaging.MessagingApi calls are
mocked so no real network/API call is ever made.
"""

from unittest.mock import MagicMock, patch

from linebot.v3.messaging import TextMessage

from app.line.client import LineClient


class TestLineClient:
    def test_push_text_calls_push_message_with_single_text_message(self):
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_api_cls.return_value = mock_api

            client.push_text("U1", "hello")

            mock_api.push_message.assert_called_once()
            request = mock_api.push_message.call_args[0][0]
            assert request.to == "U1"
            assert request.messages[0].text == "hello"

    def test_push_messages_forwards_given_messages(self):
        client = LineClient("token")
        message = TextMessage(text="hello there")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_api_cls.return_value = mock_api

            client.push_messages("U1", [message])

            mock_api.push_message.assert_called_once()
            request = mock_api.push_message.call_args[0][0]
            assert request.to == "U1"
            assert request.messages == [message]

    def test_reply_text_calls_reply_message(self):
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_api_cls.return_value = mock_api

            client.reply_text("reply-token", "hi there")

            mock_api.reply_message.assert_called_once()
            request = mock_api.reply_message.call_args[0][0]
            assert request.reply_token == "reply-token"
            assert request.messages[0].text == "hi there"

    def test_get_profile_returns_dict(self):
        """Regression test: linebot.v3.messaging response models subclass
        pydantic.v1.BaseModel, which exposes `.dict()`, not `.model_dump()`
        (that's pydantic v2). A mock with only `.dict` configured -- not
        `.model_dump` -- catches the AttributeError this class used to raise
        against the real SDK.
        """
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_profile = MagicMock(spec=["dict"])
            mock_profile.dict.return_value = {"user_id": "U1", "display_name": "Alice"}
            mock_api.get_profile.return_value = mock_profile
            mock_api_cls.return_value = mock_api

            result = client.get_profile("U1")

            mock_api.get_profile.assert_called_once_with("U1")
            assert result == {"user_id": "U1", "display_name": "Alice"}

    def test_get_group_summary_returns_dict(self):
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_summary = MagicMock(spec=["dict"])
            mock_summary.dict.return_value = {"group_id": "G1", "group_name": "Team A"}
            mock_api.get_group_summary.return_value = mock_summary
            mock_api_cls.return_value = mock_api

            result = client.get_group_summary("G1")

            mock_api.get_group_summary.assert_called_once_with("G1")
            assert result == {"group_id": "G1", "group_name": "Team A"}
