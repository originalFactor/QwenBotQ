# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Session-scoped messaging; the model cannot choose a bot or destination."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.exception import ApiNotAvailable

from .contracts import (
    ChatMessage,
    FeatureError,
    MessageDeliveryError,
    MessageSource,
    MessageView,
    SentMessage,
)


class MessageBot(Protocol):
    self_id: str

    async def get_msg(self, *, message_id: int) -> dict[str, Any]: ...
    async def call_api(self, api: str, **data: Any) -> Any: ...
    async def send_msg(
        self,
        *,
        message: str | Message,
        message_type: str | None = None,
        user_id: int | None = None,
        group_id: int | None = None,
        auto_escape: bool = False,
    ) -> dict[str, Any]: ...


def delivery_error(
    error: ActionFailed | NetworkError | ApiNotAvailable,
) -> MessageDeliveryError:
    """Keep actionable protocol diagnostics without dumping the response payload."""
    if isinstance(error, ActionFailed):
        details = ", ".join(
            f"{key}={str(error.info[key])[:500]!r}"
            for key in ("retcode", "message", "wording", "msg")
            if error.info.get(key) is not None
        )
        return MessageDeliveryError(
            f"OneBot send_msg 被拒绝（ActionFailed）：{details or '服务端未提供错误原因'}"
        )
    if isinstance(error, NetworkError):
        return MessageDeliveryError(
            f"OneBot send_msg 网络异常（NetworkError），发送结果不确定，已停止重发：{error.msg}"
        )
    return MessageDeliveryError(
        "OneBot send_msg 不可用（ApiNotAvailable），请检查机器人连接。"
    )


def sent_message_id(result: Any) -> int:
    """Validate a receipt without treating missing confirmation as safe to retry."""
    try:
        value = result["message_id"]
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError("Invalid message_id type")
        return int(value)
    except (KeyError, TypeError, ValueError) as error:
        raise MessageDeliveryError(
            "OneBot send_msg 返回的 message_id 无效，发送结果不确定，已停止重发。"
        ) from error


def describe_message(
    message_id: int,
    sender_id: str,
    time: datetime,
    message: Message,
    *,
    reply_id: int | None = None,
) -> ChatMessage:
    """Only inspect direct segments, never fetch or expand a reply."""
    replies = message["reply"]
    return ChatMessage(
        message_id=message_id,
        sender_id=sender_id,
        time=time,
        text=message.extract_plain_text(),
        reply_id=(int(replies[0].data["id"]) if replies else reply_id),
        mentions=[str(s.data["qq"]) for s in message["at"]],
        images=[
            str(url)
            for s in message["image"]
            if (url := s.data.get("url") or s.data.get("file"))
        ],
        other_segments=[
            s.type for s in message if s.type not in ("text", "reply", "at", "image")
        ],
    )


@dataclass(frozen=True)
class MessageService:
    session_id: str
    bot: MessageBot
    source: MessageSource

    async def send(self, text: str, reply_to: int | None = None) -> SentMessage:
        if not text.strip() or len(text) > 10000:
            raise FeatureError("发送内容须为1到10000个字符且不能全为空白。")
        message = Message(MessageSegment.text(text))
        if reply_to is not None:
            await self.source.get(reply_to)
            message = MessageSegment.reply(reply_to) + message
        peer_id = int(self.session_id[1:])
        try:
            if self.session_id.startswith("g"):
                result = await self.bot.send_msg(
                    message_type="group", group_id=peer_id, message=message
                )
            else:
                result = await self.bot.send_msg(
                    message_type="private", user_id=peer_id, message=message
                )
        except (ActionFailed, NetworkError, ApiNotAvailable) as error:
            raise delivery_error(error) from error
        message_id = sent_message_id(result)
        self.source.remember(
            describe_message(
                message_id,
                self.bot.self_id,
                datetime.now(timezone.utc),
                message,
            )
        )
        return SentMessage(message_id=message_id, reply_id=reply_to)

    async def get_message(self, message_id: int, depth: int = 1) -> MessageView:
        if not 0 <= depth <= 5:
            raise FeatureError("引用展开深度须为0到5。")
        return await self._view(message_id, depth, set())

    async def _view(
        self,
        message_id: int,
        depth: int,
        visited: set[int],
    ) -> MessageView:
        message = await self.source.get(message_id)
        view = MessageView(**message.model_dump())
        visited.add(message_id)
        if depth and message.reply_id is not None and message.reply_id not in visited:
            try:
                view.reply = await self._view(message.reply_id, depth - 1, visited)
            except FeatureError:
                view.reply_unavailable = True
        return view

    async def recent_messages(self, count: int) -> list[ChatMessage]:
        if not 1 <= count <= 100:
            raise FeatureError("消息数量须为1到100。")
        return await self.source.recent(count)

    def close(self) -> None:
        self.source.clear()
