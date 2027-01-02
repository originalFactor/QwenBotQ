# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""QQ commands, authorization and message adaptation for the agent API."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timezone
import re
from typing import Annotated, Any, NoReturn

from arclet.alconna import Alconna, Args, Option, Arparma
from httpx2 import HTTPError
from nonebot import on_message, on_command
from nonebot.adapters.onebot.v11 import (
    Bot,
    MessageEvent,
    MessageSegment,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.exception import ApiNotAvailable
from nonebot.log import logger
from nonebot.params import Depends
from nonebot.permission import SUPERUSER
from nonebot.rule import Rule
from nonebot_plugin_alconna import MultiVar, on_alconna, Match
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.settings import ModelSettings

from ..application import Help
from ..database import (
    User,
    get_vip,
    Agent,
    get_session_agent,
    get_session_unsafe_allowed,
    set_session_agent,
)
from ..bot_utils import (
    require,
    get_session_id,
    reply_segment,
    at_sender,
    is_group_admin_or_owner,
)
from ..settings import config
from ..services.admin import AdminService
from ..services.assistant import AssistantService
from ..services.contracts import (
    ChatMessage,
    FeatureError,
    InvocationContext,
    MessageDeliveryError,
)
from ..services.messages import delivery_error, describe_message, sent_message_id
from .context import HarnessContext
from .delivery import ParagraphSender
from .harness import AgentHarness
from .integration import get_sysprompt
from .service import get_harness
from .tools import AgentDependencies
from .types import (
    AgentRequestError,
    HarnessEvent,
    MissingResponseError,
)

Help.append_help("""
【AI 助手】
@我 <消息> — 与 AI 对话
可直接用自然语言请求签到、转账、搜索等功能；误唤醒时 AI 可静默退出
使用智能体 <名称> — 切换本会话智能体（群聊仅群管/群主或超管，unsafe 群聊需超管授权）
更改模型 [模型ID] — 切换 AI 模型
会话信息 — 查看当前会话状态
添加智能体 <名称> <提示词> [选项] — 添加智能体（unsafe 私聊默认可用，群聊需超管授权）
清空上下文 — 清空当前会话上下文（群聊仅群管/群主，私聊任意用户可自行清空）
删除智能体 <名称> — 删除智能体（创建者或超级管理员）
修改智能体 <名称> [选项] — 修改智能体属性（创建者或超级管理员）
!renewvip <会话ID> <天数> — 续期 AI VIP（仅超级管理员）
""")
Help.append_superuser_help("""
【AI unsafe 授权】
!unsafe [群会话ID] <True|False> — 授权或撤销群聊使用 unsafe（仅超管，群内可省略会话ID）
""")


def strict_to_me(event: MessageEvent, bot: Bot) -> bool:
    return (
        event.message_type == "private"
        or MessageSegment.at(bot.self_id) in event.original_message
    )


def not_from_bot(event: MessageEvent, bot: Bot) -> bool:
    "排除机器人自身发出的消息（如文件/图片回传事件）"
    return str(event.user_id) != bot.self_id


def has_text(event: MessageEvent) -> bool:
    "排除无文本且无图片的内容（纯文件等）"
    return bool(event.get_plaintext().strip()) or bool(event.message["image"])


def describe_event(event: MessageEvent) -> tuple[ChatMessage, ChatMessage | None]:
    current = describe_message(
        event.message_id,
        event.get_user_id(),
        datetime.fromtimestamp(event.time, timezone.utc),
        event.original_message,
        reply_id=event.reply.message_id if event.reply else None,
    )
    quoted = (
        describe_message(
            event.reply.message_id,
            str(event.reply.sender.user_id or ""),
            datetime.fromtimestamp(event.reply.time, timezone.utc),
            event.reply.message,
        )
        if event.reply
        else None
    )
    return current, quoted


LLMMatcher = on_message(rule=Rule(strict_to_me, not_from_bot, has_text), priority=20)


class ModelLogger:
    """Log responses, reasoning and tool calls; optionally publish paragraphs."""

    def __init__(self, send: Callable[[str], Awaitable[None]] | None = None) -> None:
        self.parts: list[str] = []
        self.reasoning: list[str] = []
        self.session_id = ""
        self.paragraphs = ParagraphSender(send) if send is not None else None

    def flush(self) -> None:
        if self.reasoning:
            logger.debug(
                "AI reasoning [{}]：{}", self.session_id, "".join(self.reasoning)
            )
            self.reasoning.clear()
        if self.parts:
            logger.info("AI 正文 [{}]：{}", self.session_id, "".join(self.parts))
            self.parts.clear()

    async def __call__(self, event: HarnessEvent) -> None:
        self.session_id = event.session_id
        if event.kind == "text_delta":
            self.parts.append(event.text)
        elif event.kind == "reasoning_delta":
            self.reasoning.append(event.text)
        elif event.kind == "model_response":
            self.flush()
        elif event.kind in ("tool_call", "native_tool_call"):
            tool_name = (
                f"native:{event.tool_name}"
                if event.kind == "native_tool_call"
                else event.tool_name
            )
            logger.debug(
                "AI tool call [{}] [{}] {}：{}",
                self.session_id,
                event.tool_call_id,
                tool_name,
                event.text,
            )
        elif event.kind == "compaction_failed":
            logger.warning("AI 历史摘要失败，本轮回答已保存。")
        if self.paragraphs is not None:
            await self.paragraphs(event)


@LLMMatcher.handle()
async def llm(
    user: Annotated[User, require()],
    event: MessageEvent,
    bot: Bot,
    harness: Annotated[AgentHarness[AgentDependencies], Depends(get_harness)],
) -> NoReturn:
    assert config.ai
    session_id = get_session_id(event)
    has_vip, _ = await get_vip(session_id)
    if not has_vip:
        await LLMMatcher.finish("\n请先开通 AI VIP !", at_sender=at_sender(event))

    models = config.ai.models
    if user.model not in models:
        if not models:
            await LLMMatcher.finish("\n尚未配置可用模型。", at_sender=at_sender(event))
        model_id = next(iter(models))
        await user.set({User.model: model_id})

    agent = await get_sysprompt(await get_session_agent(session_id))
    if agent is None:
        await set_session_agent(session_id, "DEFAULT")
        agent = await get_sysprompt("DEFAULT")
    assert agent is not None
    unsafe_allowed = await get_session_unsafe_allowed(session_id)
    if agent.unsafe and not unsafe_allowed:
        await LLMMatcher.finish(
            "\n本群尚未获得 unsafe 使用授权，请联系超级管理员。",
            at_sender=at_sender(event),
        )

    prompt = event.get_plaintext().strip()
    if event.message["image"] and not models[user.model].support_images:
        if event.message_type == "private" and not prompt:
            await LLMMatcher.finish()
        await LLMMatcher.finish(
            "\n当前模型不支持图片输入，请更换支持图片的模型或仅发送文本。",
            at_sender=at_sender(event),
        )
    settings: ModelSettings = {
        "temperature": agent.temperature,
        "frequency_penalty": agent.frequency_penalty,
        "presence_penalty": agent.presence_penalty,
    }
    if models[user.model].protocol == "responses":
        settings["thinking"] = agent.thinking
    else:
        settings["extra_body"] = {
            "thinking": {"type": "enabled" if agent.thinking else "disabled"}
        }
    if agent.max_tokens is not None:
        settings["max_tokens"] = agent.max_tokens
    anchor, quoted = describe_event(event)

    async def send_paragraph(text: str) -> None:
        try:
            result = await bot.send(event, MessageSegment.text(text))
        except (ActionFailed, NetworkError, ApiNotAvailable) as error:
            raise delivery_error(error) from error
        sent_message_id(result)

    send_tool_enabled = agent.send_tool_enabled
    observer = ModelLogger(None if send_tool_enabled else send_paragraph)
    bound = harness.bind(
        HarnessContext(
            session_id=session_id,
            user_id=event.get_user_id(),
            invocation=InvocationContext(
                bot_id=bot.self_id,
                is_superuser=event.get_user_id() in config.supermgr_ids,
                is_group_admin=is_group_admin_or_owner(event),
                unsafe_allowed=unsafe_allowed,
                reply_id=event.reply.message_id if event.reply else None,
                message_id=event.message_id,
                message_anchor=anchor,
                quoted_message=quoted,
            ),
        )
    )
    try:
        await bound.run(
            str(event.message).strip(),
            model=user.model,
            instructions=agent.prompt,
            model_settings=settings,
            unsafe=agent.unsafe,
            use_send_tool=agent.use_send_tool,
            register_tools=agent.register_tools,
            tool_overrides=agent.tool_overrides,
            on_event=observer,
        )
    except AgentRequestError as error:
        await LLMMatcher.finish(reply_segment(event.message_id) + str(error))
    except MissingResponseError as error:
        logger.warning("AI 未发送回应 [{}]：{}", session_id, error)
        await LLMMatcher.finish(str(error))
    except MessageDeliveryError as error:
        logger.warning("AI 消息发送失败 [{}]：{}", session_id, error)
        # The delivery path itself failed. Do not replay the text or send an
        # automatic error reply over that same path. Log notices remain bounded
        # by their own deduplication and silent sending-failure handling.
        await LLMMatcher.finish()
    except TimeoutError:
        await LLMMatcher.finish(
            reply_segment(event.message_id) + "本轮处理超时，请稍后重试。"
        )
    except (AgentRunError, HTTPError) as error:
        logger.warning("AI 请求失败：{}", type(error).__name__)
        await LLMMatcher.finish(
            reply_segment(event.message_id)
            + "上游服务异常或本轮执行预算已用尽，请稍后重试。"
        )
    finally:
        observer.flush()
    await LLMMatcher.finish()


# 使用智能体匹配器
prompt_cmd = Alconna("使用智能体", Args["prompt_name?", str])
PromptMatcher = on_alconna(prompt_cmd, block=True)


@PromptMatcher.handle()
async def set_prompt(
    prompt_name: Match[str],
    event: MessageEvent,
) -> NoReturn:
    "使用智能体"

    if not prompt_name.available:
        await PromptMatcher.finish(
            "\n用法：使用智能体 <智能体名称>\n"
            "可用值：DEFAULT, UNSAFE 或已创建的智能体名称",
            at_sender=at_sender(event),
        )

    session_id = get_session_id(event)

    assert config.ai
    service = AssistantService(
        session_id,
        event.get_user_id(),
        config.ai,
        event.get_user_id() in config.supermgr_ids or is_group_admin_or_owner(event),
    )
    try:
        result = await service.use_agent(prompt_name.result)
    except FeatureError as error:
        await PromptMatcher.finish("\n" + str(error), at_sender=at_sender(event))
    await PromptMatcher.finish("\n" + result, at_sender=at_sender(event))


unsafe_cmd = Alconna("!unsafe", Args["session_id?", str]["enabled?", bool])
UnsafeMatcher = on_alconna(
    unsafe_cmd,
    permission=SUPERUSER,
    priority=1,
    block=True,
)


@UnsafeMatcher.handle()
async def set_unsafe(
    session_id: Match[str],
    enabled: Match[bool],
    event: MessageEvent,
) -> NoReturn:
    current_session = get_session_id(event)
    if (
        current_session.startswith("g")
        and session_id.available
        and not enabled.available
        and session_id.result.lower() in ("true", "false")
    ):
        target = current_session
        allow = session_id.result.lower() == "true"
    elif session_id.available and enabled.available:
        target = session_id.result
        allow = enabled.result
    else:
        await UnsafeMatcher.finish(
            "用法：群内 !unsafe <True|False>；私聊 !unsafe <群会话ID，如 g123456> <True|False>"
        )
    service = AdminService(
        current_session, event.get_user_id() in config.supermgr_ids, False
    )
    try:
        result = await service.set_group_unsafe(target, allow)
    except FeatureError as error:
        await UnsafeMatcher.finish(str(error))
    await UnsafeMatcher.finish(result)


# 清空当前会话上下文
ClearContextMatcher = on_command("清空上下文", block=True)


@ClearContextMatcher.handle()
async def clear_context(
    event: MessageEvent,
    harness: Annotated[AgentHarness[AgentDependencies], Depends(get_harness)],
) -> NoReturn:
    "清空当前会话上下文（群聊仅群管/群主，私聊任意用户可自行清空）"

    session_id = get_session_id(event)
    is_superuser = event.get_user_id() in config.supermgr_ids
    if session_id.startswith("g"):
        if not (is_superuser or is_group_admin_or_owner(event)):
            await ClearContextMatcher.finish(
                "\n仅群管/群主（或超级管理员）可以清空本群上下文。",
                at_sender=at_sender(event),
            )

    try:
        await harness.clear(session_id)
    except TimeoutError:
        await ClearContextMatcher.finish(
            "\n等待本会话请求结束时超时，请稍后重新清空上下文。",
            at_sender=at_sender(event),
        )
    await ClearContextMatcher.finish(
        "\n已清空本会话的上下文。", at_sender=at_sender(event)
    )


# 更换模型匹配器
model_cmd = Alconna("更改模型", Args["model_id?", str])
ModelChangeMatcher = on_alconna(model_cmd, block=True)


@ModelChangeMatcher.handle()
async def model_change(
    user: Annotated[User, require()],
    model_id: Match[str],
    event: MessageEvent,
) -> NoReturn:
    "更改模型"

    assert config.ai
    if not model_id.available or model_id.result not in config.ai.models:
        await ModelChangeMatcher.finish(
            "\n请指定一个正确的目标模型。\n支持的模型：\n\n"
            + (
                "\n\n".join(
                    [
                        f"ID: {_[0]}\n"
                        f"名称: {_[1].name}\n"
                        f"最大上下文长度：{_[1].context_length} tokens\n"
                        f"最长输出长度：{_[1].max_tokens} tokens\n"
                        f"简介：{_[1].detail}"
                        for _ in config.ai.models.items()
                    ]
                )
            ),
            at_sender=at_sender(event),
        )
    await user.set({User.model: model_id.result})
    await ModelChangeMatcher.finish("\n成功为您更换模型。", at_sender=at_sender(event))


SessionMatcher = on_command("会话信息", block=True)


@SessionMatcher.handle()
async def session_info(
    event: MessageEvent,
) -> NoReturn:
    "查看会话信息"

    session_id = get_session_id(event)
    vip = await get_vip(session_id)
    agent = await get_session_agent(session_id)
    unsafe_allowed = await get_session_unsafe_allowed(session_id)
    await SessionMatcher.finish(
        f"\n会话 ID：{session_id}\n"
        f"当前智能体：{agent}\n"
        f"unsafe 使用：{'允许' if unsafe_allowed else '未授权（需超管授权）'}\n"
        f"VIP 到期：{vip[1].strftime('%Y-%m-%d') if vip[1] and vip[1] > date.today() else '未开通'}",
        at_sender=at_sender(event),
    )


# 添加智能体匹配器
add_agent_cmd = Alconna(
    "添加智能体",
    Args["agent_name?", str]["prompt?", MultiVar(str)],
    Option("--temperature|-t", Args["temperature", float], help_text="温度参数"),
    Option(
        "--frequency_penalty|-f", Args["frequency_penalty", float], help_text="频率惩罚"
    ),
    Option(
        "--presence_penalty|-p", Args["presence_penalty", float], help_text="存在惩罚"
    ),
    Option("--max_tokens|-m", Args["max_tokens", int], help_text="最大输出长度"),
    Option("--thinking|-T", Args["thinking", bool], help_text="是否开启思考模式"),
    Option(
        "--use_send_tool",
        Args["use_send_tool", bool],
        help_text="是否通过 send 工具发言",
    ),
    Option(
        "--register_tools",
        Args["register_tools", bool],
        help_text="是否注册本轮工具",
    ),
    Option(
        "--tool",
        Args["tool_name", str]["enabled", bool],
        help_text="按名称启用或禁用单个工具",
    ),
    Option(
        "--unsafe|-u",
        Args["unsafe", bool],
        help_text="是否标记为unsafe（私聊默认允许，群聊需超管授权）",
    ),
)
AddAgentMatcher = on_alconna(add_agent_cmd, block=True)


@AddAgentMatcher.handle()
async def add_agent(
    user: Annotated[User, require()],
    agent_name: Match[str],
    prompt: Match[tuple[str, ...]],
    arp: Arparma[Any],
    event: MessageEvent,
) -> NoReturn:
    "添加智能体"

    if not agent_name.available or not prompt.available:
        await AddAgentMatcher.finish(
            "\n用法：添加智能体 <名称> <提示词> [选项]\n"
            "选项：\n"
            "  -t/--temperature <值> —— 温度参数 (默认1.0)\n"
            "  -f/--frequency_penalty <值> —— 频率惩罚 (默认0.0)\n"
            "  -p/--presence_penalty <值> —— 存在惩罚 (默认0.0)\n"
            "  -m/--max_tokens <值> —— 最大输出长度\n"
            "  -T/--thinking —— 是否开启思考模式 (默认False)\n"
            "  --use_send_tool <值> —— 使用 send 工具发言，False 时按完整段落流式发送 (默认True)\n"
            "  --register_tools <True|False> —— 是否注册工具 (默认True)\n"
            "  --tool <工具名> <True|False> —— 启用或禁用单个工具\n"
            "  -u/--unsafe <值> —— 标记为 unsafe（私聊默认允许，群聊需超管授权，默认False)\n",
            at_sender=at_sender(event),
        )

    if agent_name.result in ["DEFAULT", "UNSAFE"]:
        await AddAgentMatcher.finish(
            "\n不允许使用保留名称。", at_sender=at_sender(event)
        )

    existing = await Agent.get(agent_name.result)
    if existing:
        await AddAgentMatcher.finish("\n该智能体已存在。", at_sender=at_sender(event))

    agent = Agent(id=agent_name.result, prompt=" ".join(prompt.result))
    agent.owner = user.id
    if (t := arp.query[float]("temperature.temperature")) is not None:
        agent.temperature = t
    if (f := arp.query[float]("frequency_penalty.frequency_penalty")) is not None:
        agent.frequency_penalty = f
    if (p := arp.query[float]("presence_penalty.presence_penalty")) is not None:
        agent.presence_penalty = p
    if (m := arp.query[int]("max_tokens.max_tokens")) is not None:
        agent.max_tokens = m
    if (t := arp.query[bool]("thinking.thinking")) is not None:
        agent.thinking = t
    if (u := arp.query[bool]("unsafe.unsafe")) is not None:
        agent.unsafe = u
    if (s := arp.query[bool]("use_send_tool.use_send_tool")) is not None:
        agent.use_send_tool = s
    if (enabled := arp.query[bool]("register_tools.register_tools")) is not None:
        agent.register_tools = enabled
    if (tool_name := arp.query[str]("tool.tool_name")) is not None:
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_:-]*", tool_name) is None:
            await AddAgentMatcher.finish("工具名称格式无效。")
        agent.tool_overrides[tool_name] = bool(arp.query[bool]("tool.enabled"))
    await agent.insert()
    await AddAgentMatcher.finish(
        f"\n已成功添加智能体 {agent_name.result}",
        at_sender=at_sender(event),
    )


# 删除智能体匹配器
del_agent_cmd = Alconna("删除智能体", Args["agent_name?", str])
DelAgentMatcher = on_alconna(del_agent_cmd, block=True)


@DelAgentMatcher.handle()
async def del_agent(
    user: Annotated[User, require()],
    agent_name: Match[str],
    event: MessageEvent,
) -> NoReturn:
    "删除智能体"

    if not agent_name.available:
        await DelAgentMatcher.finish(
            "\n用法：删除智能体 <名称>",
            at_sender=at_sender(event),
        )

    if agent_name.result in ["DEFAULT", "UNSAFE"]:
        await DelAgentMatcher.finish(
            "\n不允许删除保留智能体。", at_sender=at_sender(event)
        )

    agent = await Agent.get(agent_name.result)
    if not agent:
        await DelAgentMatcher.finish("\n该智能体不存在。", at_sender=at_sender(event))

    if not (user.id in config.supermgr_ids or (agent.owner and agent.owner == user.id)):
        await DelAgentMatcher.finish(
            "\n您没有权限管理该智能体。", at_sender=at_sender(event)
        )

    await agent.delete()
    await DelAgentMatcher.finish(
        f"\n已成功删除智能体 {agent_name.result}",
        at_sender=at_sender(event),
    )


# 修改智能体匹配器
edit_agent_cmd = Alconna(
    "修改智能体",
    Args["agent_name?", str],
    Option("--prompt", Args["prompt", MultiVar(str)], help_text="提示词"),
    Option("--temperature|-t", Args["temperature", float], help_text="温度参数"),
    Option(
        "--frequency_penalty|-f", Args["frequency_penalty", float], help_text="频率惩罚"
    ),
    Option(
        "--presence_penalty|-p", Args["presence_penalty", float], help_text="存在惩罚"
    ),
    Option("--max_tokens|-m", Args["max_tokens", int], help_text="最大输出长度"),
    Option("--thinking|-T", Args["thinking", bool], help_text="是否开启思考模式"),
    Option(
        "--use_send_tool",
        Args["use_send_tool", bool],
        help_text="是否通过 send 工具发言",
    ),
    Option(
        "--register_tools",
        Args["register_tools", bool],
        help_text="是否注册本轮工具",
    ),
    Option(
        "--tool",
        Args["tool_name", str]["enabled", bool],
        help_text="按名称启用或禁用单个工具",
    ),
    Option(
        "--unsafe|-u",
        Args["unsafe", bool],
        help_text="是否标记为unsafe（私聊默认允许，群聊需超管授权）",
    ),
)
EditAgentMatcher = on_alconna(edit_agent_cmd, block=True)


@EditAgentMatcher.handle()
async def edit_agent(
    user: Annotated[User, require()],
    agent_name: Match[str],
    arp: Arparma[Any],
    event: MessageEvent,
) -> NoReturn:
    "修改智能体"

    if not agent_name.available:
        await EditAgentMatcher.finish(
            "\n用法：修改智能体 <名称> [选项]\n"
            "选项：\n"
            "  --prompt <提示词> —— 修改提示词\n"
            "  -t/--temperature <值> —— 温度参数\n"
            "  -f/--frequency_penalty <值> —— 频率惩罚\n"
            "  -p/--presence_penalty <值> —— 存在惩罚\n"
            "  -m/--max_tokens <值> —— 最大输出长度\n"
            "  -T/--thinking —— 是否开启思考模式 (默认False)\n"
            "  --use_send_tool <值> —— 使用 send 工具发言，False 时按完整段落流式发送 (默认True)\n"
            "  --register_tools <True|False> —— 是否注册工具 (默认True)\n"
            "  --tool <工具名> <True|False> —— 启用或禁用单个工具\n"
            "  -u/--unsafe <值> —— 标记为 unsafe（私聊默认允许，群聊需超管授权，默认False)\n",
            at_sender=at_sender(event),
        )

    if agent_name.result in ["DEFAULT", "UNSAFE"]:
        await EditAgentMatcher.finish(
            "\n不允许修改保留智能体。", at_sender=at_sender(event)
        )

    agent = await Agent.get(agent_name.result)
    if not agent:
        await EditAgentMatcher.finish("\n该智能体不存在。", at_sender=at_sender(event))

    if not (user.id in config.supermgr_ids or (agent.owner and agent.owner == user.id)):
        await EditAgentMatcher.finish(
            "\n您没有权限管理该智能体。", at_sender=at_sender(event)
        )

    updates: dict[str, str | float | int | bool] = {}
    if (pr := arp.query[tuple[str, ...]]("prompt.prompt")) is not None:
        updates["prompt"] = " ".join(pr)
    if (t := arp.query[float]("temperature.temperature")) is not None:
        updates["temperature"] = t
    if (f := arp.query[float]("frequency_penalty.frequency_penalty")) is not None:
        updates["frequency_penalty"] = f
    if (p := arp.query[float]("presence_penalty.presence_penalty")) is not None:
        updates["presence_penalty"] = p
    if (m := arp.query[int]("max_tokens.max_tokens")) is not None:
        updates["max_tokens"] = m
    if (t := arp.query[bool]("thinking.thinking")) is not None:
        updates["thinking"] = t
    if (u := arp.query[bool]("unsafe.unsafe")) is not None:
        updates["unsafe"] = u
    if (s := arp.query[bool]("use_send_tool.use_send_tool")) is not None:
        updates["use_send_tool"] = s
    if (enabled := arp.query[bool]("register_tools.register_tools")) is not None:
        updates["register_tools"] = enabled
    if (tool_name := arp.query[str]("tool.tool_name")) is not None:
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_:-]*", tool_name) is None:
            await EditAgentMatcher.finish("工具名称格式无效。")
        updates[f"tool_overrides.{tool_name}"] = bool(arp.query[bool]("tool.enabled"))

    if not updates:
        await EditAgentMatcher.finish(
            "\n请至少指定一个要修改的选项。", at_sender=at_sender(event)
        )

    await agent.set(updates)
    await EditAgentMatcher.finish(
        f"\n已成功修改智能体 {agent_name.result}，"
        f"更新了：{', '.join(updates.keys())}",
        at_sender=at_sender(event),
    )
