# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Typed business ports and results; importing these never loads plugins."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from pydantic import BaseModel, Field


class FeatureError(ValueError):
    """An expected business rejection suitable for model feedback."""


class MessageDeliveryError(RuntimeError):
    """Delivery failed or its outcome is unknown; never ask the model to resend."""


@dataclass(frozen=True)
class InvocationContext:
    bot_id: str
    is_superuser: bool = False
    is_group_admin: bool = False
    reply_id: int | None = None
    message_id: int | None = None
    message_anchor: "ChatMessage | None" = None
    quoted_message: "ChatMessage | None" = None
    unsafe_allowed: bool = False


class ChatMessage(BaseModel):
    """One message with CQ-formatted text and no implicit reply expansion."""

    message_id: int
    sender_id: str
    time: datetime
    text: str
    reply_id: int | None = None
    mentions: list[str] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    other_segments: list[str] = Field(default_factory=list)


class MessageView(ChatMessage):
    reply: "MessageView | None" = None
    reply_unavailable: bool = False


class SentMessage(BaseModel):
    message_id: int
    reply_id: int | None = None


class MessageSource(Protocol):
    async def get(self, message_id: int) -> ChatMessage: ...
    async def recent(self, count: int) -> list[ChatMessage]: ...
    def remember(self, message: ChatMessage) -> None: ...
    def clear(self) -> None: ...


class MessageActions(Protocol):
    async def send(self, text: str, reply_to: int | None = None) -> SentMessage: ...
    async def get_message(self, message_id: int, depth: int = 1) -> MessageView: ...
    async def recent_messages(self, count: int) -> list[ChatMessage]: ...
    def close(self) -> None: ...


class UserInfo(BaseModel):
    user_id: str
    nickname: str
    coins: int
    signed_in: bool
    sign_expire: date
    model: str
    partner_id: str | None = None


class SignResult(BaseModel):
    already_signed: bool
    awarded_coins: int
    balance: int
    expire: date


class TransferResult(BaseModel):
    target_id: str
    target_nickname: str
    amount: int
    balance: int


class RankEntry(BaseModel):
    rank: int
    user_id: str
    nickname: str
    coins: int


class Ranking(BaseModel):
    scope: str
    entries: list[RankEntry]
    caller_rank: int


class PartnerResult(BaseModel):
    user_id: str
    nickname: str
    expire: date


class MemberInfo(BaseModel):
    user_id: str
    nickname: str


class GalleryInfo(BaseModel):
    title: str
    url: str
    category: str
    rating: float
    published: str
    page_count: int | None = None
    tags: list[str] = Field(default_factory=list)


class GalleryPage(BaseModel):
    query: str
    galleries: list[GalleryInfo]
    next_cursor: int | None


class SessionInfo(BaseModel):
    session_id: str
    agent: str
    vip_expire: date | None
    unsafe_allowed: bool = False


class ModelInfo(BaseModel):
    model_id: str
    name: str
    detail: str
    support_images: bool


class UserActions(Protocol):
    async def info(self, user_id: str | None = None) -> UserInfo: ...
    async def sign_in(self) -> SignResult: ...
    async def transfer(self, target_id: str, amount: int) -> TransferResult: ...
    async def ranking(self) -> Ranking: ...


class BindingActions(Protocol):
    async def bind_partner(self) -> PartnerResult: ...


class GalleryActions(Protocol):
    async def search(self, query: str, limit: int, exhentai: bool) -> GalleryPage: ...
    async def next_page(self) -> GalleryPage: ...


class GroupActions(Protocol):
    async def members(self, query: str) -> list[MemberInfo]: ...
    async def mute(self, user_id: str, seconds: int) -> str: ...
    async def kick(self, user_id: str, reject_rejoin: bool) -> str: ...
    async def retract(self) -> str: ...
    async def review_request(self, approve: bool, reason: str) -> str: ...


class AssistantActions(Protocol):
    async def session_info(self) -> SessionInfo: ...
    async def models(self) -> list[ModelInfo]: ...
    async def change_model(self, model_id: str) -> str: ...
    async def use_agent(self, name: str) -> str: ...


class AdminActions(Protocol):
    async def renew_vip(self, session_id: str, days: int) -> str: ...
    async def set_group_unsafe(self, session_id: str, enabled: bool) -> str: ...
    async def recall_sessions(self) -> list[str]: ...
    async def set_recall_listener(self, session_id: str, enabled: bool) -> str: ...


class HelpActions(Protocol):
    async def help(self) -> str: ...
