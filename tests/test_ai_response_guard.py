# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""One native reminder for a missing send, then terminal failure or silent abort."""

import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import UsageLimits

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    Conversation,
    MemoryConversationStore,
    MissingResponseError,
    ModelSpec,
    RunRequest,
    business_toolset,
)
from qwenbotq.services.contracts import SentMessage, SignResult


def harness_for(stream, *, messages, users=None, store=None, **kwargs):
    return AgentHarness(
        models={"test": ModelSpec(FunctionModel(stream_function=stream))},
        store=store if store is not None else MemoryConversationStore(),
        deps_type=AgentDependencies,
        dependencies=lambda request: AgentDependencies(
            request.session_id, request.user_id, messages=messages, users=users
        ),
        toolsets=[business_toolset],
        **kwargs,
    )


def assert_reminder(messages):
    # The provider adapter renders native retry feedback as model-visible parts.
    reminder = "\n".join(
        str(getattr(part, "content", "")) for part in messages[-1].parts
    )
    assert reminder.count("必须实际调用 send") == 1
    assert "abort" in reminder


@pytest.mark.parametrize("resolution", ["send", "abort", "ignore"])
def test_missing_send_gets_one_reminder_and_checks_only_the_current_run(
    resolution,
):
    async def scenario():
        service = AsyncMock()
        service.send.return_value = SentMessage(message_id=90)
        store = MemoryConversationStore()
        previous = Conversation(
            [
                ModelRequest([UserPromptPart("旧问题")]),
                ModelResponse(
                    [ToolCallPart("send", {"text": "旧回复"}, tool_call_id="old")]
                ),
                ModelRequest(
                    [ToolReturnPart("send", {"message_id": 80}, tool_call_id="old")]
                ),
                ModelResponse([TextPart("上一轮已发送")]),
            ]
        )
        await store.save("u7", previous)
        step = 0
        events = []

        async def stream(messages, info):
            nonlocal step
            step += 1
            assert info.instructions == "仅调用方提示词"
            if step == 1:
                yield "只写正文，用户不会收到"
            elif step == 2:
                assert_reminder(messages)
                if resolution == "send":
                    yield {0: DeltaToolCall("send", '{"text":"你好！"}')}
                elif resolution == "abort":
                    yield {0: DeltaToolCall("abort", "{}")}
                else:
                    yield "仍然只写正文"
            else:
                assert step == 3 and resolution == "send"
                service.send.assert_awaited_once_with("你好！", None)
                yield "已发送"

        async def observe(event):
            events.append(event.kind)

        harness = harness_for(stream, messages=service, store=store)
        try:
            request = RunRequest("u7", "7", "test", "hi", instructions="仅调用方提示词")
            if resolution == "ignore":
                with pytest.raises(
                    MissingResponseError, match="^模型未能正常回应，请联系开发者$"
                ):
                    await harness.run(request, on_event=observe)
                assert await store.load("u7") == previous
                assert step == 2
            else:
                result = await harness.run(request, on_event=observe)
                assert result.aborted == (resolution == "abort")
                assert result.usage.requests == (2 if result.aborted else 3)
                if result.aborted:
                    assert await store.load("u7") == previous
                else:
                    assert result.usage.tool_calls == 1
                    assert events.count("answer") == events.count("completed") == 1
            if resolution != "send":
                service.send.assert_not_awaited()
                assert "answer" not in events and "completed" not in events
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_reminder_continues_the_graph_without_repeating_business_operations():
    async def scenario():
        service = AsyncMock()
        service.send.return_value = SentMessage(message_id=90)
        users = AsyncMock()
        users.sign_in.return_value = SignResult(
            already_signed=False, awarded_coins=5, balance=15, expire=date(2027, 1, 2)
        )
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            if step == 1:
                yield {0: DeltaToolCall("daily_sign_in", "{}")}
            elif step == 2:
                yield "签到完成，余额15。"
            elif step == 3:
                assert_reminder(messages)
                users.sign_in.assert_awaited_once_with()
                yield {0: DeltaToolCall("send", '{"text":"签到完成，余额15。"}')}
            else:
                assert step == 4
                yield "已发送"

        harness = harness_for(stream, messages=service, users=users)
        try:
            result = await harness.run(RunRequest("u7", "7", "test", "帮我签到"))
            assert result.usage.requests == 4 and result.usage.tool_calls == 2
            users.sign_in.assert_awaited_once_with()
            service.send.assert_awaited_once_with("签到完成，余额15。", None)
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_reminder_does_not_override_the_request_budget():
    async def scenario():
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            yield "没有调用 send"

        service = AsyncMock()
        harness = harness_for(
            stream, messages=service, usage_limits=UsageLimits(request_limit=1)
        )
        try:
            with pytest.raises(UsageLimitExceeded):
                await harness.run(RunRequest("u7", "7", "test", "hi"))
            assert step == 1
            service.send.assert_not_awaited()
            assert not (await harness.store.load("u7")).messages
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_reminder_does_not_suggest_a_disabled_abort_tool():
    async def scenario():
        step = 0
        service = AsyncMock()
        service.send.return_value = SentMessage(message_id=90)

        async def stream(messages, info):
            nonlocal step
            step += 1
            assert not info.output_tools
            assert info.instructions == "原始指令"
            if step == 1:
                yield "未发送"
            elif step == 2:
                reminder = str(messages[-1].parts)
                assert "必须实际调用 send" in reminder and "abort" not in reminder
                yield {0: DeltaToolCall("send", '{"text":"收到"}')}
            else:
                yield "完成"

        harness = harness_for(stream, messages=service)
        try:
            await harness.run(
                RunRequest(
                    "u7",
                    "7",
                    "test",
                    "hi",
                    instructions="原始指令",
                    tool_overrides={"abort": False},
                )
            )
            service.send.assert_awaited_once_with("收到", None)
        finally:
            await harness.aclose()

    asyncio.run(scenario())
