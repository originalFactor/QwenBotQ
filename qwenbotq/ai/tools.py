# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Declarative tools and typed dependencies shared by the default harness."""

from dataclasses import dataclass, field
from typing import Annotated, Protocol

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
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
from .web import (
    DeepSeekSearchClient,
    FetchClient,
    FetchResult,
    ImageSearchResult,
    SearchCount,
    SearchImageInput,
    SearchQuery,
    TextSearchResult,
    WebURL,
)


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
    deepseek_search: DeepSeekSearchClient | None = field(default=None, kw_only=True)
    fetch: FetchClient | None = field(default=None, kw_only=True)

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


async def _deepseek_search_available(
    ctx: RunContext[AgentDependencies], definition: ToolDefinition
) -> ToolDefinition | None:
    return definition if ctx.deps.deepseek_search is not None else None


async def _fetch_available(
    ctx: RunContext[AgentDependencies], definition: ToolDefinition
) -> ToolDefinition | None:
    return definition if ctx.deps.fetch is not None else None


@default_toolset.tool(prepare=_deepseek_search_available)
async def text_search(
    ctx: RunContext[AgentDependencies],
    query: SearchQuery,
    count: SearchCount = 10,
    ori_question: SearchQuery | None = None,
    localization: str = "",
    need_content: bool = False,
) -> TextSearchResult:
    """主动调用 DeepSeek 风格 Search API 查询网页，返回来源、摘要和可选正文。

    Args:
        query: 关键词；支持 site:、-site:、lang:、after:、before: 和精确短语。
        count: 结果数量，1到50。
        ori_question: 用户原始问题，可帮助理解搜索意图。
        localization: 用于结果本地化的 IP 地址，默认不指定。
        need_content: 是否返回网页正文，默认只取摘要。
    """
    assert ctx.deps.deepseek_search is not None
    return await ctx.deps.deepseek_search.text_search(
        query,
        count=count,
        ori_question=ori_question,
        localization=localization,
        need_content=need_content,
    )


@default_toolset.tool(prepare=_deepseek_search_available)
async def image_search(
    ctx: RunContext[AgentDependencies],
    query: SearchQuery | None = None,
    image: SearchImageInput | None = None,
    count: SearchCount = 10,
    ori_question: SearchQuery | None = None,
    localization: str = "",
    need_content: bool = False,
) -> ImageSearchResult:
    """搜索图片；仅传 query 为以文搜图，传 image 为以图搜图（可附 query）。

    Args:
        query: 搜索词；以图搜图时可省略。
        image: 查询图片，url/base64 二选一，可通过 region 指定相对裁剪坐标。
        count: 结果数量，1到50。
        ori_question: 用户原始问题。
        localization: 用于结果本地化的 IP 地址。
        need_content: 是否返回图文交织的页面内容。返回链接不代表已向QQ发送图片。
    """
    if query is None and image is None:
        raise ModelRetry("请提供 query 搜索词或 image 查询图片。")
    assert ctx.deps.deepseek_search is not None
    return await ctx.deps.deepseek_search.image_search(
        query,
        image=image,
        count=count,
        ori_question=ori_question,
        localization=localization,
        need_content=need_content,
    )


@default_toolset.tool(prepare=_fetch_available)
async def web_fetch(ctx: RunContext[AgentDependencies], url: WebURL) -> FetchResult:
    """通过配置的 Fetch API 阅读 HTTP/HTTPS 链接，返回标题与 Markdown 正文。

    Args:
        url: 要阅读的完整网页地址，不能携带用户名或密码。
    """
    assert ctx.deps.fetch is not None
    return await ctx.deps.fetch.fetch(url)
