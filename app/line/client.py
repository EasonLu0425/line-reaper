"""Facade over the LINE Messaging API client.

No unit tests target this module directly (per the RED-phase test list);
it exists so other modules (notifier, jobs) have a concrete type to depend
on. Implemented against `line-bot-sdk` v3's `linebot.v3.messaging` package.
"""

from __future__ import annotations

from typing import Any

from linebot.v3.messaging import (
    ApiClient,
    Configuration,
    MessagingApi,
    PushMessageRequest,
    ReplyMessageRequest,
    TextMessage,
)


class LineClient:
    def __init__(self, channel_access_token: str) -> None:
        self._channel_access_token = channel_access_token

    def push_text(self, to: str, text: str) -> None:
        self.push_messages(to, [TextMessage(text=text)])

    def push_messages(self, to: str, messages: list[Any]) -> None:
        with ApiClient(Configuration(access_token=self._channel_access_token)) as api_client:
            MessagingApi(api_client).push_message(
                PushMessageRequest(to=to, messages=messages)
            )

    def reply_text(self, reply_token: str, text: str) -> None:
        with ApiClient(Configuration(access_token=self._channel_access_token)) as api_client:
            MessagingApi(api_client).reply_message(
                ReplyMessageRequest(reply_token=reply_token, messages=[TextMessage(text=text)])
            )

    def get_profile(self, user_id: str) -> dict[str, Any]:
        with ApiClient(Configuration(access_token=self._channel_access_token)) as api_client:
            profile = MessagingApi(api_client).get_profile(user_id)
        # line-bot-sdk response models subclass pydantic.v1.BaseModel (not
        # pydantic v2), so `.dict()` is the correct accessor -- `.model_dump()`
        # doesn't exist on them and raises AttributeError at runtime.
        return profile.dict()

    def get_group_summary(self, group_id: str) -> dict[str, Any]:
        with ApiClient(Configuration(access_token=self._channel_access_token)) as api_client:
            summary = MessagingApi(api_client).get_group_summary(group_id)
        return summary.dict()
