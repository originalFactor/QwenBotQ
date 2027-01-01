# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"会话智能体绑定数据模型"

from beanie import Document
from pydantic import Field

from .utils import noid


class SessionAgent(Document):
    "会话智能体绑定（按会话ID记录）"

    id: str = Field(default_factory=noid)  # 会话ID g{group_id}/u{user_id}
    agent: str = "DEFAULT"  # 当前智能体名称
    unsafe_allowed: bool = False  # 群聊须经超管授权；私聊始终允许


async def get_session_agent(session_id: str) -> str:
    "获取指定会话的当前智能体名称"
    rec = await SessionAgent.get(session_id)
    return rec.agent if rec else "DEFAULT"


async def set_session_agent(session_id: str, agent: str) -> None:
    "设置指定会话的当前智能体名称"
    await SessionAgent.get_motor_collection().update_one(
        {"_id": session_id}, {"$set": {"agent": agent}}, upsert=True
    )


async def get_session_unsafe_allowed(session_id: str) -> bool:
    "私聊默认允许 unsafe，群聊读取超管授权；旧记录默认未授权。"
    if session_id.startswith("u"):
        return True
    if not session_id.startswith("g"):
        return False
    rec = await SessionAgent.get(session_id)
    return rec.unsafe_allowed if rec else False


async def set_session_unsafe_allowed(session_id: str, enabled: bool) -> None:
    "仅更新群聊授权字段，避免与智能体切换相互覆盖。"
    if not session_id.startswith("g"):
        raise ValueError("unsafe 授权仅适用于群会话。")
    await SessionAgent.get_motor_collection().update_one(
        {"_id": session_id}, {"$set": {"unsafe_allowed": enabled}}, upsert=True
    )
