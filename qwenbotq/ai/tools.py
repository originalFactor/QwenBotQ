# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Declarative tools and typed dependencies shared by the default harness."""

from dataclasses import dataclass, field
from typing import Annotated, Protocol

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import FunctionToolset

from ..services.contracts import (
    AdminActions,
    AssistantActions,
    BindingActions,
    GalleryActions,
    GroupActions,
    HelpActions,
    InvocationContext,
    MessageActions,
    UserActions,
)
from .context import HarnessContext


class SearchPage(BaseModel):
    title: str
    url: str
    summary: str = ""
    publishedAt: str = ""


class SearchImage(BaseModel):
    contentUrl: str
    hostPageUrl: str


class WebSearchResult(BaseModel):
    pages: list[SearchPage] = Field(default_factory=list)
    images: list[SearchImage] = Field(default_factory=list)


class SearchClient(Protocol):
    async def search(
        self, query: str, *, freshness: str, include: str, exclude: str, count: int
    ) -> WebSearchResult: ...


@dataclass(frozen=True)
class AgentDependencies:
    session_id: str
    user_id: str
    search: SearchClient | None = None
    users: UserActions | None = None
    binding: BindingActions | None = None
    galleries: GalleryActions | None = None
    group: GroupActions | None = None
    assistant: AssistantActions | None = None
    admin: AdminActions | None = None
    help: HelpActions | None = None
    can_moderate: bool = False
    can_manage_session: bool = False
    recalls_available: bool = False
    messages: MessageActions | None = None
    invocation: InvocationContext | None = field(default=None, kw_only=True)

    @property
    def context(self) -> HarnessContext:
        """Current actor and session; native RunContext keeps these out of schemas."""
        return HarnessContext(self.session_id, self.user_id, self.invocation)


default_toolset = FunctionToolset[AgentDependencies](id="qwenbotq", max_retries=2)


async def _search_available(
    ctx: RunContext[AgentDependencies], definition: ToolDefinition
) -> ToolDefinition | None:
    return definition if ctx.deps.search is not None else None


@default_toolset.tool(prepare=_search_available)
async def web_search(
    ctx: RunContext[AgentDependencies],
    query: Annotated[str, Field(min_length=1)],
    freshness: str = "noLimit",
    include: str = "",
    exclude: str = "",
    count: Annotated[int, Field(ge=1, le=50)] = 10,
) -> WebSearchResult:
    """从互联网搜索资料，返回标题、摘要、发布时间与图片。

    Args:
        query: 搜索词。
        freshness: noLimit、oneDay、oneWeek、oneMonth、oneYear 或日期范围。
        include: 限定域名，多个域名用逗号或竖线分隔。
        exclude: 排除域名，多个域名用逗号或竖线分隔。
        count: 返回结果数量，范围为 1 到 50。
    """
    assert ctx.deps.search is not None
    return await ctx.deps.search.search(
        query, freshness=freshness, include=include, exclude=exclude, count=count
    )
