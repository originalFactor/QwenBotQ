# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Pre-registered business tools; services and authority come from the adapter."""

from typing import Annotated, Any, Literal

from pydantic import Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import FunctionToolset, ToolsetTool

from ..services.contracts import (
    FeatureError,
    ChatMessage,
    MessageView,
    SentMessage,
    GalleryPage,
    MemberInfo,
    ModelInfo,
    PartnerResult,
    Ranking,
    SessionInfo,
    SignResult,
    TransferResult,
    UserInfo,
)
from .tools import AgentDependencies

UserId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$")]
SessionId = Annotated[str, Field(pattern=r"^[gu][1-9][0-9]{0,19}$")]
Port = Literal[
    "users", "binding", "galleries", "group", "assistant", "admin", "help", "messages"
]


class _BusinessTools(FunctionToolset[AgentDependencies]):
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, Any],
        ctx: RunContext[AgentDependencies],
        tool: ToolsetTool[AgentDependencies],
    ) -> Any:
        try:
            return await super().call_tool(name, tool_args, ctx, tool)
        except FeatureError as error:
            raise ModelRetry(str(error)) from error


business_toolset = _BusinessTools(
    id="features",
    max_retries=2,
    sequential=True,
)


def requires(
    port: Port,
    *,
    moderate: bool = False,
    manage_session: bool = False,
    recalls: bool = False,
):
    async def prepare(
        ctx: RunContext[AgentDependencies], definition: ToolDefinition
    ) -> ToolDefinition | None:
        if getattr(ctx.deps, port) is None:
            return None
        if moderate and not ctx.deps.can_moderate:
            return None
        if manage_session and not ctx.deps.can_manage_session:
            return None
        if recalls and not ctx.deps.recalls_available:
            return None
        return definition

    return prepare


@business_toolset.tool(prepare=requires("messages"))
async def send(
    ctx: RunContext[AgentDependencies],
    text: Annotated[str, Field(min_length=1, max_length=10000)],
    reply_to: int | None = None,
) -> SentMessage:
    """向用户发言的唯一通道，立即向当前会话发送文本，可多次调用。

    问候、澄清问题、进展和最终结果都必须通过此工具实际发送；assistant 正文和
    最终回答只记日志，用户看不到。结束本轮前须发送需要用户看到的内容。
    例如用户说“hi”，应调用 send(text="你好！")，只在正文写“你好！”不会送达。

    Args:
        text: 用户应看到的文本；仅作为纯文本发送，不解析 CQ 码。
        reply_to: 可选的当前会话消息 ID；省略则不引用，不会自动串联回复。
    """
    assert ctx.deps.messages is not None
    return await ctx.deps.messages.send(text, reply_to)


@business_toolset.tool(prepare=requires("messages"))
async def get_message(
    ctx: RunContext[AgentDependencies],
    message_id: int,
    depth: Annotated[int, Field(ge=0, le=5)] = 1,
) -> MessageView:
    """查看当前会话的一条消息，保留消息 ID、引用 ID 和图片地址。

    Args:
        message_id: 要查看的当前会话消息 ID。
        depth: 额外展开的引用层数，默认1，0仅当前消息，最多5层。
    """
    assert ctx.deps.messages is not None
    return await ctx.deps.messages.get_message(message_id, depth)


@business_toolset.tool(prepare=requires("messages"))
async def get_recent_messages(
    ctx: RunContext[AgentDependencies],
    count: Annotated[int, Field(ge=1, le=100)] = 20,
) -> list[ChatMessage]:
    """从 OneBot 服务端读取本会话以触发消息为止最近 n 条消息。

    Args:
        count: 需要的消息数，1到100；包含触发消息，不含之后到达的消息。
    """
    assert ctx.deps.messages is not None
    return await ctx.deps.messages.recent_messages(count)


@business_toolset.tool(prepare=requires("help"))
async def get_bot_help(ctx: RunContext[AgentDependencies]) -> str:
    """查看当前可用功能及使用说明，可用自然语言请求这些功能。"""
    assert ctx.deps.help is not None
    return await ctx.deps.help.help()


@business_toolset.tool(prepare=requires("users"))
async def get_user_info(
    ctx: RunContext[AgentDependencies],
    user_id: UserId | None = None,
) -> UserInfo:
    """查询用户的积分、签到、模型与今日绑定。

    Args:
        user_id: 要查询的其他用户QQ号；查询自己时省略，当前发送者已自动注入。
    """
    assert ctx.deps.users is not None
    return await ctx.deps.users.info(user_id)


@business_toolset.tool(prepare=requires("users"))
async def daily_sign_in(ctx: RunContext[AgentDependencies]) -> SignResult:
    """为当前发送者每日签到领取积分，已签到不会重复发放。"""
    assert ctx.deps.users is not None
    return await ctx.deps.users.sign_in()


@business_toolset.tool(prepare=requires("users"))
async def transfer_coins(
    ctx: RunContext[AgentDependencies],
    target_id: UserId,
    amount: Annotated[int, Field(gt=0)],
) -> TransferResult:
    """按用户明确请求，从当前发送者账户向指定QQ转账积分。不能代扣其他用户。"""
    assert ctx.deps.users is not None
    return await ctx.deps.users.transfer(target_id, amount)


@business_toolset.tool(prepare=requires("users"))
async def get_coin_ranking(ctx: RunContext[AgentDependencies]) -> Ranking:
    """查询积分前十与自己的实际名次，群聊优先限定本群成员。"""
    assert ctx.deps.users is not None
    return await ctx.deps.users.ranking()


@business_toolset.tool(prepare=requires("binding"))
async def bind_daily_partner(ctx: RunContext[AgentDependencies]) -> PartnerResult:
    """在当前群为发送者随机绑定今日老公；已有绑定时返回原结果。"""
    assert ctx.deps.binding is not None
    return await ctx.deps.binding.bind_partner()


@business_toolset.tool(prepare=requires("galleries"))
async def search_galleries(
    ctx: RunContext[AgentDependencies],
    query: Annotated[str, Field(min_length=1)],
    limit: Annotated[int, Field(ge=1, le=10)] = 5,
    exhentai: bool = False,
) -> GalleryPage:
    """按关键词搜索 E-Hentai 图库，返回标题、标签和链接，并保存本会话翻页位置。"""
    assert ctx.deps.galleries is not None
    return await ctx.deps.galleries.search(query, limit, exhentai)


@business_toolset.tool(prepare=requires("galleries"))
async def next_gallery_page(ctx: RunContext[AgentDependencies]) -> GalleryPage:
    """继续当前会话最近一次图库搜索的下一页，与命令搜索共享翻页状态。"""
    assert ctx.deps.galleries is not None
    return await ctx.deps.galleries.next_page()


@business_toolset.tool(prepare=requires("group"))
async def find_group_members(
    ctx: RunContext[AgentDependencies],
    query: Annotated[str, Field(min_length=1)],
) -> list[MemberInfo]:
    """按群名片、昵称或QQ号查找当前群成员，确认需要操作的目标身份。"""
    assert ctx.deps.group is not None
    return await ctx.deps.group.members(query)


@business_toolset.tool(prepare=requires("group", moderate=True))
async def mute_group_member(
    ctx: RunContext[AgentDependencies],
    user_id: UserId,
    seconds: Annotated[int, Field(ge=0, le=2592000)] = 3600,
) -> str:
    """按管理员明确请求禁言当前群成员，当前群和管理员身份已自动注入。

    Args:
        user_id: 被禁言或解禁的目标成员QQ号。
        seconds: 禁言秒数，0 表示解除禁言。
    """
    assert ctx.deps.group is not None
    return await ctx.deps.group.mute(user_id, seconds)


@business_toolset.tool(prepare=requires("group", moderate=True))
async def kick_group_member(
    ctx: RunContext[AgentDependencies],
    user_id: UserId,
    reject_rejoin: bool = False,
) -> str:
    """按管理员明确请求踢出当前群成员，当前群和管理员身份已自动注入。

    Args:
        user_id: 要踢出的目标成员QQ号。
        reject_rejoin: 只有用户明确要求禁止再次加入时才设为 True。
    """
    assert ctx.deps.group is not None
    return await ctx.deps.group.kick(user_id, reject_rejoin)


@business_toolset.tool(prepare=requires("group", moderate=True))
async def retract_replied_message(ctx: RunContext[AgentDependencies]) -> str:
    """撤回当前请求实际引用的本群消息；不接受任意消息ID或其他群的消息。"""
    assert ctx.deps.group is not None
    return await ctx.deps.group.retract()


@business_toolset.tool(prepare=requires("group", moderate=True))
async def review_group_request(
    ctx: RunContext[AgentDependencies],
    approve: bool,
    reason: str = "无",
) -> str:
    """处理本次消息引用的加群申请；只能使用机器人此前发出的申请记录。"""
    assert ctx.deps.group is not None
    return await ctx.deps.group.review_request(approve, reason)


@business_toolset.tool(prepare=requires("assistant"))
async def get_session_info(ctx: RunContext[AgentDependencies]) -> SessionInfo:
    """查看当前会话ID、智能体、AI VIP到期日期与unsafe使用授权。"""
    assert ctx.deps.assistant is not None
    return await ctx.deps.assistant.session_info()


@business_toolset.tool(prepare=requires("assistant"))
async def list_ai_models(ctx: RunContext[AgentDependencies]) -> list[ModelInfo]:
    """列出已配置的模型ID、说明和图片输入支持，不返回API地址或凭证。"""
    assert ctx.deps.assistant is not None
    return await ctx.deps.assistant.models()


@business_toolset.tool(prepare=requires("assistant"))
async def change_ai_model(ctx: RunContext[AgentDependencies], model_id: str) -> str:
    """更改当前发送者后续请求使用的模型，需使用已配置的模型ID。"""
    assert ctx.deps.assistant is not None
    return await ctx.deps.assistant.change_model(model_id)


@business_toolset.tool(prepare=requires("assistant", manage_session=True))
async def use_session_agent(ctx: RunContext[AgentDependencies], name: str) -> str:
    """切换本会话后续请求的智能体，群聊限群管理且unsafe须经超管授权。"""
    assert ctx.deps.assistant is not None
    return await ctx.deps.assistant.use_agent(name)


@business_toolset.tool(prepare=requires("admin"))
async def set_group_unsafe(
    ctx: RunContext[AgentDependencies],
    session_id: Annotated[str, Field(pattern=r"^g[1-9][0-9]{0,19}$")],
    enabled: bool,
) -> str:
    """按超管明确请求授权或撤销指定群的unsafe使用权限，仅超管私聊可调用。"""
    assert ctx.deps.admin is not None
    return await ctx.deps.admin.set_group_unsafe(session_id, enabled)


@business_toolset.tool(prepare=requires("admin"))
async def renew_ai_vip(
    ctx: RunContext[AgentDependencies],
    session_id: SessionId,
    days: Annotated[int, Field(ge=0)],
) -> str:
    """按超级用户明确请求为指定会话续期AI VIP，仅超级用户私聊可调用。"""
    assert ctx.deps.admin is not None
    return await ctx.deps.admin.renew_vip(session_id, days)


@business_toolset.tool(prepare=requires("admin", recalls=True))
async def list_recall_listeners(ctx: RunContext[AgentDependencies]) -> list[str]:
    """列出当前监听撤回图片的会话，仅超级用户私聊可调用。"""
    assert ctx.deps.admin is not None
    return await ctx.deps.admin.recall_sessions()


@business_toolset.tool(prepare=requires("admin", recalls=True))
async def set_recall_listener(
    ctx: RunContext[AgentDependencies],
    session_id: SessionId,
    enabled: bool,
) -> str:
    """按超级用户明确请求添加或移除撤回图片监听，仅超级用户私聊可调用。"""
    assert ctx.deps.admin is not None
    return await ctx.deps.admin.set_recall_listener(session_id, enabled)
