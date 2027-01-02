# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Checks message adapters inside an already loaded, offline NoneBot runtime."""

from types import SimpleNamespace
from itertools import product
from typing import cast
from unittest.mock import AsyncMock, Mock, patch

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter, Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import GroupMessageEvent
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.exception import FinishedException
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage


async def verify_message_adapters():
    from config.ai import AgentLike
    from qwenbotq.ai import (
        BoundAgentHarness,
        AgentHarness,
        InvocationContext,
        MissingResponseError,
        RunRequest,
        business_toolset,
    )
    from qwenbotq.ai import dependencies
    from qwenbotq.ai import plugin as ai_plugin
    from qwenbotq.ai.plugin import (
        describe_event,
        ModelLogger,
        LLMMatcher,
    )
    from qwenbotq.ai.types import HarnessEvent
    from qwenbotq.services.onebot_messages import OneBotMessageSource
    from qwenbotq.services.messages import MessageService
    from qwenbotq.services.contracts import MessageDeliveryError
    from nonebot.message import _event_preprocessors

    def stub_harness(run):
        harness = SimpleNamespace(run=AsyncMock(side_effect=run))
        harness.bind = lambda context: BoundAgentHarness(
            cast(AgentHarness, harness), context
        )
        return harness

    bot = Bot(nonebot.get_adapter(Adapter), "100")
    current = MessageSegment.reply(40) + MessageSegment.at(100) + "看一下"
    current += MessageSegment.image("https://example.com/current.png")
    current += MessageSegment.face(14)
    quoted = MessageSegment.reply(30) + "第一层引用"
    quoted += MessageSegment.at(9)
    quoted += MessageSegment.image("https://example.com/quote.png")
    event = GroupMessageEvent.model_validate(
        dict(
            time=1800000000,
            self_id=100,
            post_type="message",
            message_type="group",
            sub_type="normal",
            message_id=50,
            user_id=7,
            group_id=3,
            message=current,
            original_message=current.copy(),
            raw_message=str(current),
            font=0,
            sender={"user_id": 7, "nickname": "用户", "role": "member"},
            reply=dict(
                time=1799999999,
                message_type="group",
                message_id=40,
                real_id=40,
                sender={"user_id": 8},
                message=quoted,
            ),
        )
    )
    assert not any(
        p.call.__module__ == "qwenbotq.ai.message_log" for p in _event_preprocessors
    )
    anchor, quoted_message = describe_event(event)
    assert anchor.message_id == 50 and anchor.reply_id == 40
    assert anchor.text == str(current)
    assert "[CQ:face,id=14]" in anchor.text
    assert quoted_message is not None and quoted_message.reply_id == 30
    assert quoted_message.text == str(quoted)
    assert anchor.images == ["https://example.com/current.png"]
    assert quoted_message.images == ["https://example.com/quote.png"]

    request = RunRequest(
        "g3",
        "7",
        "test",
        "聊天",
        context=InvocationContext(
            "100", message_id=50, message_anchor=anchor, quoted_message=quoted_message
        ),
    )
    with patch.object(dependencies, "get_bot", return_value=bot):
        deps = dependencies.build_dependencies(request, None)
        assert isinstance(deps.messages, MessageService)
        assert deps.messages.session_id == "g3"
        assert isinstance(deps.messages.source, OneBotMessageSource)
        assert deps.messages.source.anchor == anchor
        assert (await deps.messages.get_message(40, 0)).reply_id == 30
        names = await business_toolset.get_tools(
            RunContext(
                deps=deps,
                model=TestModel(),
                usage=RunUsage(),
            )
        )
        assert {"send", "get_message", "get_recent_messages"} <= names.keys()

    send = AsyncMock()
    info = Mock()
    debug = Mock()
    with (
        patch.object(LLMMatcher, "send", send),
        patch("qwenbotq.ai.plugin.logger.info", info),
        patch("qwenbotq.ai.plugin.logger.debug", debug),
    ):
        observer = ModelLogger()
        await observer(HarnessEvent("reasoning_delta", "g3", text="思考"))
        await observer(HarnessEvent("reasoning_delta", "g3", text="片段"))
        await observer(HarnessEvent("text_delta", "g3", text="日志中的"))
        await observer(HarnessEvent("text_delta", "g3", text="完整正文"))
        await observer(HarnessEvent("model_response", "g3"))
        assert info.call_args.args[2] == "日志中的完整正文"
        debug.assert_called_once_with("AI reasoning [{}]：{}", "g3", "思考片段")
        for kind in ("tool_call", "native_tool_call"):
            await observer(
                HarnessEvent(
                    kind,
                    "g3",
                    text='{"query":"资料"}',
                    tool_name="web_search",
                    tool_call_id="call_1",
                )
            )
        assert [call.args[3] for call in debug.call_args_list[1:]] == [
            "web_search",
            "native:web_search",
        ]
        assert all(
            call.args[1:3] == ("g3", "call_1") and call.args[4] == '{"query":"资料"}'
            for call in debug.call_args_list[1:]
        )
        for kind in ("answer", "completed", "context_compacted", "aborted"):
            await observer(HarnessEvent(kind, "g3", text="不发送"))
        observer.flush()
        assert debug.call_count == 3
        await observer(HarnessEvent("reasoning_delta", "g3", text="中断片段"))
        observer.flush()
        observer.flush()
        assert debug.call_count == 4
        assert debug.call_args.args[2] == "中断片段"
        send.assert_not_awaited()

    from qwenbotq.database import Agent

    assert Agent.model_construct(id="旧智能体", prompt="旧提示词").use_send_tool is True
    assert (
        Agent.model_construct(id="旧智能体", prompt="旧提示词").register_tools is True
    )
    with patch.object(Agent, "get_motor_collection", return_value=Mock()):
        assert (
            Agent.model_validate(
                dict(id="兼容智能体", prompt="旧提示词", prompt_injection="none")
            ).register_tools
            is False
        )
    # Execute the real command handlers without writing deployment documents.
    agent_record = SimpleNamespace(
        owner="7", tool_overrides={"abort": False}, insert=AsyncMock(), set=AsyncMock()
    )
    documents = Mock(return_value=agent_record)
    documents.get = AsyncMock(return_value=None)
    parsed = ai_plugin.add_agent_cmd.parse(
        "添加智能体 工具助手 测试提示词 --register_tools False --tool send False"
    )
    from nonebot_plugin_alconna import Match

    with (
        patch.object(ai_plugin, "Agent", documents),
        patch.object(
            ai_plugin.AddAgentMatcher,
            "finish",
            AsyncMock(side_effect=FinishedException),
        ),
    ):
        with pytest.raises(FinishedException):
            await ai_plugin.add_agent(
                SimpleNamespace(id="7"),
                Match("工具助手", True),
                Match(("测试提示词",), True),
                parsed,
                event,
            )
    assert agent_record.register_tools is False
    assert agent_record.tool_overrides == {"abort": False, "send": False}
    agent_record.insert.assert_awaited_once()
    documents.get.return_value = agent_record
    with (
        patch.object(ai_plugin, "Agent", documents),
        patch.object(
            ai_plugin.EditAgentMatcher,
            "finish",
            AsyncMock(side_effect=FinishedException),
        ),
    ):
        for option, expected in (
            ("--tool transfer_coins False", {"tool_overrides.transfer_coins": False}),
            ("--tool send True", {"tool_overrides.send": True}),
            (
                "--tool native:web_search False",
                {"tool_overrides.native:web_search": False},
            ),
            ("--register_tools True", {"register_tools": True}),
        ):
            parsed = ai_plugin.edit_agent_cmd.parse(f"修改智能体 工具助手 {option}")
            assert parsed.matched
            with pytest.raises(FinishedException):
                await ai_plugin.edit_agent(
                    SimpleNamespace(id="7"), Match("工具助手", True), parsed, event
                )
            agent_record.set.assert_awaited_with(expected)
        previous = agent_record.set.await_count
        parsed = ai_plugin.edit_agent_cmd.parse(
            "修改智能体 工具助手 --tool bad.name False"
        )
        with pytest.raises(FinishedException):
            await ai_plugin.edit_agent(
                SimpleNamespace(id="7"), Match("工具助手", True), parsed, event
            )
        assert agent_record.set.await_count == previous
    plain_event = event.model_copy(
        update={
            "message": Message("请回答[文本]&")
            + MessageSegment.at(9)
            + MessageSegment.face(14),
            "original_message": Message("请回答[文本]&")
            + MessageSegment.at(9)
            + MessageSegment.face(14),
            "reply": None,
        }
    )
    for enabled, registered, send_override in product((True, False), repeat=3):
        effective_send = enabled and registered and send_override
        for command, text in (
            (ai_plugin.add_agent_cmd, "添加智能体 分段助手 请简洁回答"),
            (ai_plugin.edit_agent_cmd, "修改智能体 分段助手"),
        ):
            parsed = command.parse(
                f"{text} --use_send_tool {enabled} --register_tools {registered} --tool send {send_override}"
            )
            assert parsed.matched, parsed.error_info
            assert parsed.query[bool]("use_send_tool.use_send_tool") is enabled
            assert parsed.query[bool]("register_tools.register_tools") is registered
            assert parsed.query[str]("tool.tool_name") == "send"
            assert parsed.query[bool]("tool.enabled") is send_override
            assert not command.parse(f"{text} --register_tools invalid").matched

        async def run_turn(request, *, on_event):
            assert request.prompt == (
                "请回答&#91;文本&#93;&amp;[CQ:at,qq=9][CQ:face,id=14]"
            )
            assert request.use_send_tool is enabled
            assert request.register_tools is registered
            assert request.tool_overrides == {"send": send_override}
            assert request.send_tool_enabled is effective_send
            assert request.instructions == "自定义提示词"
            assert request.harness_context.user_id == plain_event.get_user_id()
            assert request.harness_context.group_id == str(plain_event.group_id)
            assert request.harness_context.bot_id == bot.self_id
            assert request.harness_context.message_id == plain_event.message_id
            assert request.harness_context.message_anchor is not None
            await on_event(
                HarnessEvent("text_delta", "g3", text="首段[CQ:at,qq=9]\n\n尾段")
            )
            await on_event(HarnessEvent("model_response", "g3"))
            await on_event(HarnessEvent("answer", "g3", text="不要完整重发"))
            await on_event(HarnessEvent("completed", "g3", text="不要完整重发"))

        send = AsyncMock(return_value={"message_id": 90})
        agent = AgentLike(
            prompt="自定义提示词",
            use_send_tool=enabled,
            register_tools=registered,
            tool_overrides={"send": send_override},
        )
        with (
            patch.object(ai_plugin, "get_vip", AsyncMock(return_value=(True, None))),
            patch.object(
                ai_plugin, "get_session_agent", AsyncMock(return_value="DEFAULT")
            ),
            patch.object(ai_plugin, "get_sysprompt", AsyncMock(return_value=agent)),
            patch.object(
                ai_plugin, "get_session_unsafe_allowed", AsyncMock(return_value=False)
            ),
            patch.object(
                LLMMatcher, "finish", AsyncMock(side_effect=FinishedException)
            ),
            patch.object(bot, "send", send),
        ):
            with pytest.raises(FinishedException):
                await ai_plugin.llm(
                    SimpleNamespace(id="7", model="test"),
                    plain_event,
                    bot,
                    stub_harness(run_turn),
                )
        if effective_send:
            send.assert_not_awaited()
        else:
            assert [call.args[1].type for call in send.await_args_list] == [
                "text",
                "text",
            ]
            assert [call.args[1].data["text"] for call in send.await_args_list] == [
                "首段[CQ:at,qq=9]",
                "尾段",
            ]
            assert all(call.args[0] is plain_event for call in send.await_args_list)

    for enabled, registered, send_override in product((True, False), repeat=3):
        effective_send = enabled and registered and send_override

        async def failed_turn(request, *, on_event):
            if effective_send:
                raise MessageDeliveryError("OneBot send_msg 被拒绝：retcode=1400")
            await on_event(HarnessEvent("text_delta", "g3", text="首段\n\n尾段"))

        send = AsyncMock(side_effect=ActionFailed(retcode=1400, wording="发送被拒绝"))
        finish = AsyncMock(side_effect=FinishedException)
        warning = Mock()
        agent = AgentLike(
            prompt="发送测试",
            use_send_tool=enabled,
            register_tools=registered,
            tool_overrides={"send": send_override},
        )
        with (
            patch.object(ai_plugin, "get_vip", AsyncMock(return_value=(True, None))),
            patch.object(
                ai_plugin, "get_session_agent", AsyncMock(return_value="DEFAULT")
            ),
            patch.object(ai_plugin, "get_sysprompt", AsyncMock(return_value=agent)),
            patch.object(
                ai_plugin, "get_session_unsafe_allowed", AsyncMock(return_value=False)
            ),
            patch.object(LLMMatcher, "finish", finish),
            patch.object(bot, "send", send),
            patch.object(ai_plugin.logger, "warning", warning),
        ):
            with pytest.raises(FinishedException):
                await ai_plugin.llm(
                    SimpleNamespace(id="7", model="test"),
                    plain_event,
                    bot,
                    stub_harness(failed_turn),
                )
        finish.assert_awaited_once_with()
        assert send.await_count == int(not effective_send)
        warning.assert_called_once()
        assert warning.call_args.args[1] == "g3"
        assert "1400" in str(warning.call_args.args[2])

    async def missing_response(request, *, on_event):
        raise MissingResponseError()

    finish = AsyncMock(side_effect=FinishedException)
    send = AsyncMock()
    agent = AgentLike(prompt="未发送回应测试")
    with (
        patch.object(ai_plugin, "get_vip", AsyncMock(return_value=(True, None))),
        patch.object(ai_plugin, "get_session_agent", AsyncMock(return_value="DEFAULT")),
        patch.object(ai_plugin, "get_sysprompt", AsyncMock(return_value=agent)),
        patch.object(
            ai_plugin, "get_session_unsafe_allowed", AsyncMock(return_value=False)
        ),
        patch.object(LLMMatcher, "finish", finish),
        patch.object(bot, "send", send),
        patch.object(ai_plugin.logger, "warning", Mock()),
    ):
        with pytest.raises(FinishedException):
            await ai_plugin.llm(
                SimpleNamespace(id="7", model="test"),
                plain_event,
                bot,
                stub_harness(missing_response),
            )
    finish.assert_awaited_once_with("模型未能正常回应，请联系开发者")
    send.assert_not_awaited()

    # Exercise authorization commands, selection and subsequent invocations
    # against the same in-memory document, with real matcher permission rules.
    from nonebot.adapters.onebot.v11 import PrivateMessageEvent
    from nonebot_plugin_alconna import Match
    from qwenbotq.database.sessionagent import SessionAgent

    private = PrivateMessageEvent.model_validate(
        dict(
            time=1800000000,
            self_id=100,
            post_type="message",
            message_type="private",
            sub_type="friend",
            message_id=60,
            user_id=123,
            message="!unsafe g3 True",
            raw_message="!unsafe g3 True",
            font=0,
            sender={"user_id": 123, "nickname": "超管"},
        )
    )
    assert await ai_plugin.UnsafeMatcher.permission(bot, private)
    assert await ai_plugin.UnsafeMatcher.rule(bot, private, {})
    group_superuser = plain_event.model_copy(
        update={
            "user_id": 123,
            "message": Message("!unsafe True"),
            "original_message": Message("!unsafe True"),
            "raw_message": "!unsafe True",
            "sender": plain_event.sender.model_copy(update={"user_id": 123}),
        }
    )
    assert await ai_plugin.UnsafeMatcher.permission(bot, group_superuser)
    assert await ai_plugin.UnsafeMatcher.rule(bot, group_superuser, {})
    assert not await ai_plugin.UnsafeMatcher.permission(bot, plain_event)
    unprivileged = private.model_copy(update={"user_id": 7})
    assert not await ai_plugin.UnsafeMatcher.permission(bot, unprivileged)
    for enabled in (True, False):
        parsed = ai_plugin.unsafe_cmd.parse(f"!unsafe g3 {enabled}")
        assert parsed.matched, parsed.error_info
        assert parsed.query[bool]("enabled") is enabled
        short = ai_plugin.unsafe_cmd.parse(f"!unsafe {enabled}")
        assert short.matched, short.error_info
        assert short.query[str]("session_id") == str(enabled)
        assert short.query[bool]("enabled") is None
    assert not ai_plugin.unsafe_cmd.parse("!unsafe g3 invalid").matched

    stored = SimpleNamespace(agent="DEFAULT", unsafe_allowed=False)

    async def update_permission(selector, changes, *, upsert):
        assert selector == {"_id": "g3"} and upsert
        for key, value in changes["$set"].items():
            setattr(stored, key, value)

    collection = SimpleNamespace(update_one=AsyncMock(side_effect=update_permission))
    finish_unsafe = AsyncMock(side_effect=FinishedException)
    finish_prompt = AsyncMock(side_effect=FinishedException)
    finish_llm = AsyncMock(side_effect=FinishedException)

    async def unsafe_turn(request, *, on_event):
        assert request.unsafe and request.harness_context.unsafe_allowed
        assert not request.harness_context.is_superuser
        assert not request.harness_context.is_group_admin

    harness = stub_harness(unsafe_turn)
    group_admin = plain_event.model_copy(
        update={"sender": plain_event.sender.model_copy(update={"role": "admin"})}
    )
    with (
        patch.object(SessionAgent, "get", AsyncMock(return_value=stored)),
        patch.object(SessionAgent, "get_motor_collection", return_value=collection),
        patch.object(ai_plugin.UnsafeMatcher, "finish", finish_unsafe),
        patch.object(ai_plugin.PromptMatcher, "finish", finish_prompt),
        patch.object(LLMMatcher, "finish", finish_llm),
        patch.object(ai_plugin, "get_vip", AsyncMock(return_value=(True, None))),
        patch.object(
            ai_plugin,
            "get_sysprompt",
            AsyncMock(return_value=AgentLike(prompt="unsafe", unsafe=True)),
        ),
    ):
        for caller in (unprivileged, plain_event, group_admin):
            with pytest.raises(FinishedException):
                await ai_plugin.set_unsafe(Match("g3", True), Match(True, True), caller)
        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(
                Match("g4", True), Match(True, True), group_superuser
            )
        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(
                Match("True", True), Match(False, False), private
            )
        collection.update_one.assert_not_awaited()
        with pytest.raises(FinishedException):
            await ai_plugin.set_prompt(Match("UNSAFE", True), group_admin)
        assert finish_prompt.await_args is not None
        assert "授权" in finish_prompt.await_args.args[0]
        with pytest.raises(FinishedException):
            await ai_plugin.llm(
                SimpleNamespace(model="test"), plain_event, bot, harness
            )
        harness.run.assert_not_awaited()
        assert finish_llm.await_args is not None
        assert "授权" in finish_llm.await_args.args[0]

        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(
                Match("True", True), Match(False, False), group_superuser
            )
        assert stored.unsafe_allowed and stored.agent == "DEFAULT"
        with pytest.raises(FinishedException):
            await ai_plugin.set_prompt(Match("UNSAFE", True), plain_event)
        assert stored.agent == "DEFAULT"  # A group member still cannot select.
        with pytest.raises(FinishedException):
            await ai_plugin.set_prompt(Match("UNSAFE", True), group_admin)
        assert stored.agent == "UNSAFE"
        with pytest.raises(FinishedException):
            await ai_plugin.llm(
                SimpleNamespace(model="test"), plain_event, bot, harness
            )
        harness.run.assert_awaited_once()

        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(
                Match("False", True), Match(False, False), group_superuser
            )
        assert not stored.unsafe_allowed and stored.agent == "UNSAFE"
        with pytest.raises(FinishedException):
            await ai_plugin.llm(
                SimpleNamespace(model="test"), plain_event, bot, harness
            )
        assert harness.run.await_count == 1
        assert finish_llm.await_args is not None
        assert "授权" in finish_llm.await_args.args[0]
        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(Match("g3", True), Match(True, True), private)
        assert stored.unsafe_allowed
        with pytest.raises(FinishedException):
            await ai_plugin.set_unsafe(
                Match("g3", True), Match(False, True), group_superuser
            )
        assert not stored.unsafe_allowed
