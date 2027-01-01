# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Read server-owned history with a fixed trigger cursor and a bounded turn cache."""

from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

from nonebot.adapters.onebot.v11 import Message
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.exception import ApiNotAvailable
from pydantic import TypeAdapter

from .contracts import ChatMessage, FeatureError
from .messages import MessageBot, describe_message

message_adapter = TypeAdapter(Message)


class OneBotMessageSource:
    CACHE_LIMIT = 128

    def __init__(
        self,
        bot: MessageBot,
        session_id: str,
        anchor: ChatMessage,
        quoted_message: ChatMessage | None = None,
    ) -> None:
        self.bot = bot
        self.session_id = session_id
        self.anchor = anchor
        self._cache: OrderedDict[int, ChatMessage] = OrderedDict()
        self.remember(anchor)
        if quoted_message is not None:
            self.remember(quoted_message)

    def remember(self, message: ChatMessage) -> None:
        self._cache[message.message_id] = message
        self._cache.move_to_end(message.message_id)
        while len(self._cache) > self.CACHE_LIMIT:
            self._cache.popitem(last=False)

    def clear(self) -> None:
        self._cache.clear()

    def _in_session(self, data: dict[str, Any], *, scoped: bool = False) -> bool:
        kind = data.get("message_type")
        group_id = data.get("group_id")
        peer = self.session_id[1:]
        if self.session_id.startswith("g"):
            return kind != "private" and (
                str(group_id) == peer or group_id is None and scoped
            )
        if kind == "group" or group_id is not None and kind != "private":
            return False
        sender = str(data.get("sender", {}).get("user_id", data.get("user_id", "")))
        if sender == peer:
            return kind == "private" or scoped
        target = data.get("target_id")
        return sender == self.bot.self_id and (
            str(target) == peer or target is None and scoped
        )

    @staticmethod
    def _describe(data: dict[str, Any]) -> ChatMessage:
        try:
            return describe_message(
                int(data["message_id"]),
                str(data.get("sender", {}).get("user_id", data.get("user_id", ""))),
                datetime.fromtimestamp(int(data["time"]), timezone.utc),
                message_adapter.validate_python(data["message"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise FeatureError("OneBot 返回的消息格式不完整，无法读取。") from error

    async def _history(self, cursor: int, count: int) -> list[dict[str, Any]]:
        if cursor == 0:
            # NapCat interprets zero as latest, which cannot preserve an anchor.
            raise FeatureError("消息 ID 为0，无法作为历史查询锚点。")
        group = self.session_id.startswith("g")
        api = "get_group_msg_history" if group else "get_friend_msg_history"
        target = {"group_id" if group else "user_id": int(self.session_id[1:])}
        try:
            data = await self.bot.call_api(
                api,
                **target,
                message_seq=cursor,
                count=count,
                reverseOrder=False,
            )
        except (ActionFailed, NetworkError, ApiNotAvailable) as error:
            raise FeatureError(
                "OneBot 服务端未提供可用的会话历史扩展，或锚点已失效；无法读取消息记录。"
            ) from error
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise FeatureError("OneBot 历史接口返回格式不兼容。")
        messages = data["messages"]
        if any(
            not isinstance(m, dict) or not self._in_session(m, scoped=True)
            for m in messages
        ):
            raise FeatureError("OneBot 历史结果包含其他会话的消息，已拒绝读取。")
        return messages

    async def get(self, message_id: int) -> ChatMessage:
        if message_id in self._cache:
            self._cache.move_to_end(message_id)
            return self._cache[message_id]
        try:
            data = await self.bot.get_msg(message_id=message_id)
        except (ActionFailed, NetworkError, ApiNotAvailable) as error:
            raise FeatureError("消息不存在、已撤回或当前无法读取。") from error
        if not isinstance(data, dict) or str(data.get("message_id")) != str(message_id):
            raise FeatureError("OneBot 返回的消息 ID 与请求不符。")
        if not self._in_session(data):
            # Standard get_msg omits peer metadata on some servers. A scoped
            # history query must confirm exact membership before exposing content.
            candidates = await self._history(message_id, 1)
            data = next(
                (m for m in candidates if str(m.get("message_id")) == str(message_id)),
                None,
            )
            if data is None:
                raise FeatureError("只能查看或引用当前会话内可验证的消息。")
        message = self._describe(data)
        self.remember(message)
        return message

    async def recent(self, count: int) -> list[ChatMessage]:
        if not 1 <= count <= 100:
            raise FeatureError("消息数量须为1到100。")
        if count == 1:
            return [self.anchor]
        rows = await self._history(self.anchor.message_id, count)
        # NapCat returns getMsgsIncludeSelf in chronological order. Never compare
        # QQ message IDs and never fall back to an unanchored latest query.
        anchor_index = next(
            (
                i
                for i, row in enumerate(rows)
                if str(row.get("message_id")) == str(self.anchor.message_id)
            ),
            None,
        )
        if anchor_index is None:
            raise FeatureError("服务端未返回触发消息锚点，无法保证历史查询边界。")
        result: list[ChatMessage] = []
        seen: set[int] = set()
        for row in rows[: anchor_index + 1]:
            message = self._describe(row)
            if message.message_id not in seen:
                seen.add(message.message_id)
                result.append(message)
                self.remember(message)
        return result[-count:]
