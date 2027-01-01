# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Explicit QQ delivery, scoped lookups and anchored session history."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.exception import ApiNotAvailable
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    MessageDeliveryError,
    ModelSpec,
    RunRequest,
    business_toolset,
)
from qwenbotq.services.contracts import ChatMessage, FeatureError
from qwenbotq.services.messages import MessageService
from qwenbotq.services.onebot_messages import OneBotMessageSource


def chat(message_id, text="聊天", reply_id=None, sender_id="7"):
    return ChatMessage(
        message_id=message_id,
        sender_id=sender_id,
        time=datetime.now(timezone.utc),
        text=text,
        reply_id=reply_id,
    )


def bot_mock():
    bot = AsyncMock()
    bot.self_id = "100"
    bot.send_msg.side_effect = [{"message_id": 90}, {"message_id": 91}]
    return bot


def test_send_executes_during_tool_steps_and_body_is_never_delivered():
    async def scenario():
        bot = bot_mock()
        source = OneBotMessageSource(bot, "g3", chat(50))
        service = MessageService("g3", bot, source)
        step, events = 0, []

        async def stream(messages, info):
            nonlocal step
            step += 1
            if step == 1:
                assert {"send", "get_message", "get_recent_messages"} <= {
                    t.name for t in info.function_tools
                }
                yield "仅日志可见的中间正文"
                yield {
                    0: DeltaToolCall("send", '{"text":"先发进展"}'),
                    1: DeltaToolCall("send", '{"text":"再发结果","reply_to":50}'),
                }
            else:
                # QQ delivery has already happened, before a final response exists.
                assert bot.send_msg.await_count == 2
                assert not any(e.kind == "answer" for e in events)
                yield "最终正文也只进入日志和原生模型历史"

        async def observe(event):
            events.append(event)

        conversation = MemoryConversationStore()
        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=conversation,
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("g3", "7", messages=service),
            toolsets=[business_toolset],
        )
        result = await harness.run(
            RunRequest("g3", "7", "test", "分步回复"),
            on_event=observe,
        )
        sent = [call.kwargs for call in bot.send_msg.call_args_list]
        assert [m["message"].extract_plain_text() for m in sent] == [
            "先发进展",
            "再发结果",
        ]
        assert not sent[0]["message"]["reply"]
        assert sent[1]["message"]["reply"][0].data["id"] == "50"
        assert all(m["group_id"] == 3 and "user_id" not in m for m in sent)
        assert result.usage.tool_calls == 2
        assert any(
            isinstance(p, ToolReturnPart) and p.tool_name == "send"
            for m in (await conversation.load("g3")).messages
            for p in m.parts
        )
        assert await conversation.load("u7") == await MemoryConversationStore().load(
            "u7"
        )

        # Recreating the harness reads the previously committed native tool history.
        async def continuation(messages, info):
            assert any(
                isinstance(p, ToolReturnPart) and p.tool_name == "send"
                for m in messages
                for p in m.parts
            )
            yield "继续，不发送"

        another = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=continuation))},
            store=conversation,
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("g3", "7"),
        )
        await another.run(RunRequest("g3", "7", "test", "继续"))
        assert bot.send_msg.await_count == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("previous_send", [False, True])
def test_abort_is_silent_and_cannot_undo_an_earlier_send(previous_send):
    async def scenario():
        bot = bot_mock()
        source = OneBotMessageSource(bot, "u7", chat(50))
        service = MessageService("u7", bot, source)
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            if previous_send and step == 1:
                yield {0: DeltaToolCall("send", '{"text":"已主动发送"}')}
            else:
                yield "误唤醒解释不应发送"
                yield {
                    0: DeltaToolCall("send", '{"text":"同响应不得发送"}'),
                    1: DeltaToolCall("abort", "{}"),
                }

        history = MemoryConversationStore()
        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=history,
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7", messages=service),
            toolsets=[business_toolset],
        )
        result = await harness.run(RunRequest("u7", "7", "test", "误唤醒"))
        assert result.aborted and bot.send_msg.await_count == int(previous_send)
        assert not (await history.load("u7")).messages
        assert (90 in source._cache) == previous_send

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "session_id,target,absent",
    [("u7", {"user_id": 7}, "group_id"), ("g3", {"group_id": 3}, "user_id")],
)
def test_send_omits_the_other_session_target_instead_of_sending_null(
    session_id, target, absent
):
    async def scenario():
        bot = bot_mock()

        async def strict_send(**params):
            assert absent not in params
            assert all(value is not None for value in params.values())
            assert all(params[key] == value for key, value in target.items())
            assert params["message"].extract_plain_text() == "hi"
            return {"message_id": 90}

        bot.send_msg.side_effect = strict_send
        source = OneBotMessageSource(bot, session_id, chat(50))
        result = await MessageService(session_id, bot, source).send("hi")
        assert result.message_id == 90
        assert source._cache[90].text == "hi"
        bot.send_msg.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error,diagnostic",
    [
        (
            ActionFailed(
                retcode=1400,
                message="Invalid group_id",
                wording="group_id must be a number",
                data={"ignored": "not a diagnostic field"},
            ),
            "group_id must be a number",
        ),
        (NetworkError("WebSocket call api send_msg timeout"), "发送结果不确定"),
        (ApiNotAvailable("OneBot V11"), "ApiNotAvailable"),
    ],
)
@pytest.mark.parametrize("previous_send", [False, True])
def test_delivery_failure_stops_model_retries_and_sibling_sends(
    error, diagnostic, previous_send
):
    async def scenario():
        bot = bot_mock()
        bot.send_msg.side_effect = (
            [{"message_id": 90}, error] if previous_send else error
        )
        source = OneBotMessageSource(bot, "u7", chat(50))
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            assert step <= 1 + int(
                previous_send
            ), "Delivery errors must not ask the model to resend"
            if previous_send and step == 1:
                yield {0: DeltaToolCall("send", '{"text":"已发进展"}')}
                return
            yield {
                0: DeltaToolCall("send", '{"text":"你好"}'),
                1: DeltaToolCall("send", '{"text":"不应继续发送"}'),
            }

        store = MemoryConversationStore()
        service = MessageService("u7", bot, source)
        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=store,
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7", messages=service),
            toolsets=[business_toolset],
        )
        with pytest.raises(MessageDeliveryError, match=diagnostic) as caught:
            await harness.run(RunRequest("u7", "7", "test", "hi"))
        assert caught.value.__cause__ is error
        assert "not a diagnostic field" not in str(caught.value)
        if isinstance(error, ActionFailed):
            assert "1400" in str(caught.value)
            assert "Invalid group_id" in str(caught.value)
        assert bot.send_msg.await_count == 1 + int(previous_send)
        assert step == 1 + int(previous_send)
        assert list(source._cache) == ([50, 90] if previous_send else [50])
        assert not (await store.load("u7")).messages

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "response",
    [None, {}, {"message_id": None}, {"message_id": "invalid"}, {"message_id": True}],
)
def test_invalid_send_receipt_is_not_reported_as_success_or_retried(response):
    async def scenario():
        bot = bot_mock()
        bot.send_msg.side_effect = None
        bot.send_msg.return_value = response
        source = OneBotMessageSource(bot, "u7", chat(50))
        service = MessageService("u7", bot, source)
        with pytest.raises(MessageDeliveryError, match="发送结果不确定"):
            await service.send("可能已经送达")
        bot.send_msg.assert_awaited_once()
        assert list(source._cache) == [50]

    asyncio.run(scenario())
