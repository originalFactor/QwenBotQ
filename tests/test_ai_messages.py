# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Explicit QQ delivery, scoped lookups and anchored session history."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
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
        assert all(m["group_id"] == 3 and m["user_id"] is None for m in sent)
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
