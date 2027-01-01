# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""MongoDB adapter for the engine's conversation storage protocol."""

from datetime import datetime, timezone

from ..database.sessioncontext import (
    SessionContext,
    clear_session_context,
    save_session_context,
)
from .history import Conversation, decode_history, encode_history
from .types import AgentRequestError


class MongoConversationStore:
    def __init__(self, *, retention_days: int = 30) -> None:
        if retention_days < 1:
            raise ValueError("retention_days must be positive")
        self.retention_days = retention_days

    async def load(self, session_id: str) -> Conversation:
        record = await SessionContext.get(session_id)
        if record is None:
            return Conversation()
        if record.expires_at is not None:
            expiry = record.expires_at.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                # TTL deletion is asynchronous; never use logically expired history.
                await record.delete()
                return Conversation()
        try:
            messages = decode_history(record.messages, record.message_format)
        except ValueError as error:
            raise AgentRequestError(
                "无法读取当前会话的历史格式，请联系管理员或清空上下文。"
            ) from error
        return Conversation(messages, record.total_tokens)

    async def save(self, session_id: str, conversation: Conversation) -> None:
        await save_session_context(
            session_id,
            encode_history(conversation.messages),
            conversation.total_tokens,
            retention_days=self.retention_days,
        )

    async def clear(self, session_id: str) -> None:
        await clear_session_context(session_id)
