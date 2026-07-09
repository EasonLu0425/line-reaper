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

    def test_get_profile_returns_model_dump(self):
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_profile = MagicMock()
            mock_profile.model_dump.return_value = {"userId": "U1", "displayName": "Alice"}
            mock_api.get_profile.return_value = mock_profile
            mock_api_cls.return_value = mock_api

            result = client.get_profile("U1")

            mock_api.get_profile.assert_called_once_with("U1")
            assert result == {"userId": "U1", "displayName": "Alice"}

    def test_get_group_summary_returns_model_dump(self):
        client = LineClient("token")

        with patch("app.line.client.MessagingApi") as mock_api_cls:
            mock_api = MagicMock()
            mock_summary = MagicMock()
            mock_summary.model_dump.return_value = {"groupId": "G1", "groupName": "Team A"}
            mock_api.get_group_summary.return_value = mock_summary
            mock_api_cls.return_value = mock_api

            result = client.get_group_summary("G1")

            mock_api.get_group_summary.assert_called_once_with("G1")
            assert result == {"groupId": "G1", "groupName": "Team A"}
