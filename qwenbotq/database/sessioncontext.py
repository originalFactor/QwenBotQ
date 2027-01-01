# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"会话上下文（AI 对话历史）数据模型"

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from .utils import noid


class SessionContext(Document):
    "会话持久化 AI 上下文（按会话ID记录）"

    id: str = Field(default_factory=noid)  # 会话ID g{group_id}/u{user_id}
    messages: list[dict] = Field(default_factory=list)
    message_format: Literal["openai", "pydantic-ai"] = "openai"
    total_tokens: int = 0  # 当前上下文占用量，优先使用上游统计
    expires_at: datetime | None = None

    class Settings:
        indexes = [IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0)]


async def get_session_context(session_id: str) -> SessionContext:
    "获取指定会话的上下文，不存在则创建并返回"
    rec = await SessionContext.get(session_id)
    if not rec:
        rec = SessionContext(id=session_id)
        await rec.insert()
    return rec


async def clear_session_context(session_id: str) -> None:
    "清空指定会话的上下文"
    rec = await SessionContext.get(session_id)
    if rec:
        await rec.delete()


async def save_session_context(
    session_id: str,
    messages: list[dict[str, Any]],
    total_tokens: int,
    *,
    retention_days: int = 30,
) -> None:
    """Write a completed native conversation; reads never create documents."""
    rec = await SessionContext.get(session_id)
    if rec is None:
        rec = SessionContext(id=session_id)
    rec.messages = messages
    rec.message_format = "pydantic-ai"
    rec.total_tokens = total_tokens
    rec.expires_at = datetime.now(timezone.utc) + timedelta(days=retention_days)
    await rec.save()
