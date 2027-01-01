# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

from dataclasses import dataclass

from config.ai import AgentLike, LLMConfig

from ..bot_utils import get_user
from ..database import (
    Agent,
    get_session_agent,
    get_session_unsafe_allowed,
    get_vip,
    set_session_agent,
)
from .contracts import FeatureError, ModelInfo, SessionInfo


async def get_agent(name: str, settings: LLMConfig) -> Agent | AgentLike | None:
    if name == "DEFAULT":
        return settings.default_prompts.default.model_copy()
    if name == "UNSAFE":
        return (
            settings.default_prompts.unsafe or settings.default_prompts.default
        ).model_copy(update={"unsafe": True})
    return await Agent.get(name)


@dataclass(frozen=True)
class AssistantService:
    session_id: str
    user_id: str
    settings: LLMConfig
    can_manage_session: bool

    async def session_info(self) -> SessionInfo:
        _, expire = await get_vip(self.session_id)
        return SessionInfo(
            session_id=self.session_id,
            agent=await get_session_agent(self.session_id),
            vip_expire=expire,
            unsafe_allowed=await get_session_unsafe_allowed(self.session_id),
        )

    async def models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                model_id=key,
                name=m.name,
                detail=m.detail,
                support_images=m.support_images,
            )
            for key, m in self.settings.models.items()
        ]

    async def change_model(self, model_id: str) -> str:
        if model_id not in self.settings.models:
            raise FeatureError("模型不存在，请先查询可用模型。")
        user = await get_user(self.user_id)
        await user.set({"model": model_id})
        return f"后续请求已改用 {model_id} 模型。"

    async def use_agent(self, name: str) -> str:
        if self.session_id.startswith("g") and not self.can_manage_session:
            raise FeatureError("仅本群群管理或超级用户可以切换会话智能体。")
        agent = await get_agent(name, self.settings)
        if agent is None:
            raise FeatureError("智能体不存在。")
        if agent.unsafe and not await get_session_unsafe_allowed(self.session_id):
            raise FeatureError("本群尚未获得 unsafe 使用授权，请联系超级管理员。")
        await set_session_agent(self.session_id, name)
        return f"后续请求已使用智能体 {name}。"
