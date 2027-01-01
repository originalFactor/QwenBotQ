# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Server-owned history, session verification and request-local cache lifetime."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from nonebot.exception import ApiNotAvailable
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    MissingResponseError,
    ModelSpec,
    RunRequest,
    business_toolset,
)
from qwenbotq.services.contracts import ChatMessage, FeatureError
from qwenbotq.services.messages import MessageService
from qwenbotq.services.onebot_messages import OneBotMessageSource


def row(
    message_id, *, sender=7, group: int | None = 3, reply_id=None, text="消息", **extra
):
    segments = [{"type": "text", "data": {"text": text}}]
    if reply_id is not None:
        segments.insert(0, {"type": "reply", "data": {"id": str(reply_id)}})
    result = dict(
        message_id=message_id,
        sender={"user_id": sender},
        message_type="group" if group else "private",
        time=1800000000,
        message=segments,
        **extra,
    )
    if group:
        result["group_id"] = group
    return result


def setup(session="g3"):
    bot = AsyncMock()
    bot.self_id = "100"
    anchor = ChatMessage(
        message_id=-20,
        sender_id="7",
        time=datetime.fromtimestamp(1800000000, timezone.utc),
        text="触发",
    )
    source = OneBotMessageSource(bot, session, anchor)
    return bot, source, MessageService(session, bot, source)


@pytest.mark.parametrize(
    "session,api,target",
    [
        ("g3", "get_group_msg_history", {"group_id": 3}),
        ("u7", "get_friend_msg_history", {"user_id": 7}),
    ],
)
def test_server_history_is_anchored_by_exact_id_and_excludes_new_same_second_messages(
    session, api, target
):
    async def scenario():
        bot, source, service = setup(session)
        group = 3 if session.startswith("g") else None
        bot.call_api.return_value = dict(
            messages=[
                row(900, group=group),
                row(-20, group=group),
                row(1, group=group, text="后到消息"),
            ]
        )
        for _ in range(2):
            messages = await service.recent_messages(100)
            assert [m.message_id for m in messages] == [900, -20]
            bot.call_api.assert_awaited_with(
                api,
                **target,
                message_seq=-20,
                count=100,
                reverseOrder=False,
            )
        assert (await service.recent_messages(1))[0] is source.anchor
        for invalid in (0, 101):
            with pytest.raises(FeatureError):
                await service.recent_messages(invalid)

    asyncio.run(scenario())


def test_missing_anchor_and_unsupported_extensions_never_fall_back_to_latest():
    async def scenario():
        bot, source, service = setup()
        bot.call_api.return_value = dict(messages=[row(99)])
        with pytest.raises(FeatureError, match="锚点"):
            await service.recent_messages(20)
        assert bot.call_api.await_count == 1
        bot.call_api.side_effect = ApiNotAvailable("OneBot V11")
        with pytest.raises(FeatureError, match="历史扩展"):
            await service.recent_messages(20)
        assert bot.call_api.await_count == 2
        assert all(c.kwargs["message_seq"] == -20 for c in bot.call_api.call_args_list)
        # A standard-only server can still send and get known/direct messages.
        bot.get_msg.return_value = row(5)
        assert (await service.get_message(5)).message_id == 5
        bot.send_msg.return_value = {"message_id": 90}
        await service.send("[CQ:at,qq=all]")
        assert all(s.type == "text" for s in bot.send_msg.call_args.kwargs["message"])

    asyncio.run(scenario())


def test_zero_anchor_never_requests_latest_and_cq_string_uses_adapter_validation():
    async def scenario():
        bot, source, service = setup()
        source.anchor = source.anchor.model_copy(update={"message_id": 0})
        with pytest.raises(FeatureError, match="锚点"):
            await service.recent_messages(20)
        bot.call_api.assert_not_awaited()
        data = row(5)
        data["message"] = "[CQ:reply,id=4]引用内容[CQ:at,qq=9]"
        bot.get_msg.return_value = data
        message = await service.get_message(5, 0)
        assert message.reply_id == 4 and message.mentions == ["9"]
        assert message.text == "[CQ:reply,id=4]引用内容[CQ:at,qq=9]"

    asyncio.run(scenario())


def test_lookup_depth_is_bounded_and_cross_session_results_are_rejected():
    async def scenario():
        bot, source, service = setup()
        bot.get_msg.side_effect = lambda message_id: row(
            message_id,
            reply_id=message_id - 1 if message_id > 1 else None,
        )
        view = await service.get_message(3)
        assert view.reply is not None and view.reply.message_id == 2
        assert view.reply.reply_id == 1 and view.reply.reply is None
        view = await service.get_message(3, 2)
        assert view.reply is not None and view.reply.reply is not None
        assert view.reply.reply.message_id == 1
        bot.get_msg.side_effect = None
        bot.get_msg.return_value = row(50, group=4)
        bot.call_api.return_value = dict(messages=[row(50, group=4)])
        with pytest.raises(FeatureError):
            await service.get_message(50)
        with pytest.raises(FeatureError):
            await service.send("不要发送", 50)
        bot.send_msg.assert_not_awaited()
        bot.call_api.return_value = dict(messages=[row(-20), row(50, group=4)])
        with pytest.raises(FeatureError):
            await service.recent_messages(20)

    asyncio.run(scenario())


def test_private_own_messages_require_scoped_proof_and_temporary_private_remains_private():
    async def scenario():
        bot, source, service = setup("u7")
        bot.get_msg.return_value = row(90, sender=100, group=None)
        bot.call_api.return_value = dict(messages=[row(91, sender=100, group=None)])
        with pytest.raises(FeatureError, match="当前会话"):
            await service.get_message(90)
        bot.call_api.return_value = dict(messages=[row(90, sender=100, group=None)])
        assert (await service.get_message(90)).sender_id == "100"
        bot.call_api.assert_awaited_with(
            "get_friend_msg_history",
            user_id=7,
            message_seq=90,
            count=1,
            reverseOrder=False,
        )
        data = row(92, group=None)
        data["group_id"] = 3  # OneBot temporary-private metadata
        bot.get_msg.return_value = data
        assert (await service.get_message(92)).message_id == 92
        bot.get_msg.return_value = row(93, sender=8, group=None)
        bot.call_api.return_value = dict(messages=[row(93, sender=8, group=None)])
        with pytest.raises(FeatureError):
            await service.get_message(93)

    asyncio.run(scenario())


def test_cache_is_bounded_per_turn_and_sends_are_immediately_reusable_as_reply_targets():
    async def scenario():
        bot, source, service = setup()
        for i in range(300):
            source.remember(source.anchor.model_copy(update={"message_id": i}))
        assert len(source._cache) == 128
        bot.send_msg.side_effect = [{"message_id": 900}, {"message_id": 901}]
        await service.send("第一条")
        await service.send("第二条", 900)
        bot.get_msg.assert_not_awaited()
        assert bot.send_msg.call_args.kwargs["message"]["reply"][0].data["id"] == "900"
        service.close()
        assert not source._cache

    asyncio.run(scenario())


@pytest.mark.parametrize("ending", ["complete", "abort", "missing", "error", "timeout"])
def test_dependency_scope_always_releases_message_cache(ending):
    async def scenario():
        bot, source, service = setup()
        bot.send_msg.return_value = {"message_id": 900}

        async def stream(messages, info):
            if ending == "abort":
                yield {0: DeltaToolCall("abort", "{}")}
            elif ending == "error":
                raise ConnectionError("offline")
            elif ending == "timeout":
                await asyncio.Event().wait()
            elif ending == "missing" or any(
                isinstance(part, ToolReturnPart) and part.tool_name == "send"
                for part in messages[-1].parts
            ):
                yield "正文"
            else:
                yield {0: DeltaToolCall("send", '{"text":"回复"}')}

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("g3", "7", messages=service),
            release_dependencies=lambda deps: (
                deps.messages.close() if deps.messages else None
            ),
            toolsets=[business_toolset],
            timeout_seconds=0.05 if ending == "timeout" else 5,
        )
        errors = {
            "error": ConnectionError,
            "timeout": TimeoutError,
            "missing": MissingResponseError,
        }
        if ending in errors:
            with pytest.raises(errors[ending]):
                await harness.run(RunRequest("g3", "7", "test", "请求"))
        else:
            await harness.run(RunRequest("g3", "7", "test", "请求"))
        assert not source._cache

    asyncio.run(scenario())
