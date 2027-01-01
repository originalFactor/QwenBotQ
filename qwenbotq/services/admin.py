# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

from dataclasses import dataclass
import re

from ..database import buy_vip, set_session_unsafe_allowed
from ..database.recallsess import (
    add_recall_session,
    get_recall_sessions,
    remove_recall_session,
)
from .contracts import FeatureError


@dataclass(frozen=True)
class AdminService:
    session_id: str
    is_superuser: bool
    recalls_ready: bool

    def authorize(self) -> None:
        if not self.is_superuser or not self.session_id.startswith("u"):
            raise FeatureError("仅超级用户私聊可以管理此功能。")

    async def renew_vip(self, session_id: str, days: int) -> str:
        self.authorize()
        if not re.fullmatch(r"[gu][1-9][0-9]{0,19}", session_id) or days < 0:
            raise FeatureError("会话ID或续期天数无效。")
        vip = await buy_vip(session_id, days)
        return f"已为 {session_id} 续期到 {vip.expire:%Y-%m-%d}。"

    async def set_group_unsafe(self, session_id: str, enabled: bool) -> str:
        if not self.is_superuser:
            raise FeatureError("仅超级用户可以授权或撤销 unsafe 使用权限。")
        if not re.fullmatch(r"g[1-9][0-9]{0,19}", session_id):
            raise FeatureError("请使用群会话ID：g{群号}。")
        if self.session_id.startswith("g"):
            if session_id != self.session_id:
                raise FeatureError("群聊中只能授权或撤销本群的 unsafe 使用权限。")
        elif not self.session_id.startswith("u"):
            raise FeatureError("请在群聊或私聊中管理 unsafe 使用权限。")
        await set_session_unsafe_allowed(session_id, enabled)
        return f"已{'授权' if enabled else '撤销'} {session_id} 使用 unsafe 智能体。"

    def authorize_recalls(self) -> None:
        self.authorize()
        if not self.recalls_ready:
            raise FeatureError("撤回图片组件尚未就绪。")

    async def recall_sessions(self) -> list[str]:
        self.authorize_recalls()
        return sorted(await get_recall_sessions())

    async def set_recall_listener(self, session_id: str, enabled: bool) -> str:
        self.authorize_recalls()
        if not re.fullmatch(r"[gu][1-9][0-9]{0,19}", session_id):
            raise FeatureError("会话ID无效。")
        changed = await (
            add_recall_session(session_id)
            if enabled
            else remove_recall_session(session_id)
        )
        return f"监听状态已{'更新' if changed else '保持'}：{session_id}，enabled={enabled}。"
