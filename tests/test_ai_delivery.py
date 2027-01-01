# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Per-agent delivery modes, native tool filtering and paragraph streaming."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from config.ai import AgentLike, DefaultPromptsConfig
from config.loader import fill_missing
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    HarnessEvent,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    business_toolset,
)
from qwenbotq.ai.delivery import ParagraphSender
from qwenbotq.services.contracts import SentMessage


def harness_for(stream, messages):
    return AgentHarness(
        models={"test": ModelSpec(FunctionModel(stream_function=stream))},
        store=MemoryConversationStore(),
        deps_type=AgentDependencies,
        dependencies=lambda _: AgentDependencies("u7", "7", messages=messages),
        toolsets=[business_toolset],
    )


def test_agent_delivery_setting_defaults_and_round_trips():
    assert AgentLike(prompt="旧配置").use_send_tool is True
    agent = AgentLike(prompt="流式智能体", use_send_tool=False)
    assert AgentLike.model_validate(agent.model_dump()).use_send_tool is False
    assert RunRequest("u7", "7", "test", "你好").use_send_tool is True
    prompts = {
        "default": {"prompt": "旧配置"},
        "unsafe": {"prompt": "已选择流式", "use_send_tool": False},
    }
    assert fill_missing(DefaultPromptsConfig, prompts)
    assert prompts["default"]["use_send_tool"] is True
    assert prompts["unsafe"]["use_send_tool"] is False


def test_delivery_switch_filters_only_send_and_prepends_matching_instructions():
    async def scenario():
        messages = AsyncMock()
        messages.send.return_value = SentMessage(message_id=90)
        enabled = True

        async def stream(history, info):
            names = {tool.name for tool in info.function_tools}
            assert ("send" in names) == enabled
            assert {"get_message", "get_recent_messages"} <= names
            assert info.instructions.startswith("交互指引：")
            guidance, _, _ = info.instructions.partition("自定义智能体提示词")
            if enabled:
                assert "send" in guidance and "正文仅写日志" in guidance
            else:
                assert "正文按空行分段发送" in guidance
                assert "日志" not in info.instructions
            if enabled and not any(
                getattr(part, "tool_name", None) == "send" for part in history[-1].parts
            ):
                yield {0: DeltaToolCall("send", '{"text":"完成"}')}
            else:
                yield "完成"

        harness = harness_for(stream, messages)
        # Filtering belongs to each run and must not mutate the shared toolset.
        for enabled in (True, False, True, False):
            await harness.run(
                RunRequest(
                    "u7",
                    "7",
                    "test",
                    "你好",
                    instructions="自定义智能体提示词",
                    use_send_tool=enabled,
                )
            )
        assert messages.send.await_count == 2

    asyncio.run(scenario())


def test_paragraphs_stream_before_tools_and_final_tail_is_sent_once():
    async def scenario():
        messages = AsyncMock()
        messages.recent_messages.return_value = []
        send = AsyncMock()
        sender = ParagraphSender(send)
        step = 0
        streamed = []

        async def stream(history, info):
            nonlocal step
            step += 1
            assert "send" not in {tool.name for tool in info.function_tools}
            if step == 1:
                yield "首"
                yield "段\n"
                yield "\n查询前的尾段"
                yield {0: DeltaToolCall("get_recent_messages", '{"count":1}')}
            else:
                assert [call.args[0] for call in send.await_args_list] == [
                    "首段",
                    "查询前的尾段",
                ]
                yield "结果段\r"
                yield "\n \r"
                yield "\n最后一段[CQ:at,qq=9]"

        async def observe(event):
            await sender(event)
            if event.kind == "text_delta":
                streamed[:] = [call.args[0] for call in send.await_args_list]

        harness = harness_for(stream, messages)
        result = await harness.run(
            RunRequest("u7", "7", "test", "看看历史", use_send_tool=False),
            on_event=observe,
        )
        assert streamed == ["首段", "查询前的尾段", "结果段"]
        assert [call.args[0] for call in send.await_args_list] == [
            *streamed,
            "最后一段[CQ:at,qq=9]",
        ]
        assert result.usage.tool_calls == 1
        messages.recent_messages.assert_awaited_once_with(1)
        messages.send.assert_not_awaited()
        assert sender.pending == ""

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "body,expected",
    [("误唤醒的解释", []), ("已经发出的段落\n\n未完成解释", ["已经发出的段落"])],
)
def test_streaming_abort_discards_pending_text_and_preserves_prior_history(
    body, expected
):
    async def scenario():
        async def stream(history, info):
            yield body
            yield {0: DeltaToolCall("abort", "{}")}

        send = AsyncMock()
        sender = ParagraphSender(send)
        harness = harness_for(stream, AsyncMock())
        result = await harness.run(
            RunRequest("u7", "7", "test", "误唤醒", use_send_tool=False),
            on_event=sender,
        )
        assert result.aborted and not result.output
        assert [call.args[0] for call in send.await_args_list] == expected
        assert not (await harness.store.load("u7")).messages
        assert sender.pending == ""

    asyncio.run(scenario())


def test_failed_stream_never_flushes_an_incomplete_tail():
    async def scenario():
        async def stream(history, info):
            yield "完整段落\n\n未完成"
            raise RuntimeError("上游断开")

        send = AsyncMock()
        harness = harness_for(stream, AsyncMock())
        with pytest.raises(RuntimeError, match="上游断开"):
            await harness.run(
                RunRequest("u7", "7", "test", "你好", use_send_tool=False),
                on_event=ParagraphSender(send),
            )
        send.assert_awaited_once_with("完整段落")
        assert not (await harness.store.load("u7")).messages

    asyncio.run(scenario())


def test_empty_paragraphs_and_maintenance_events_do_not_duplicate_delivery():
    async def scenario():
        send = AsyncMock()
        sender = ParagraphSender(send)
        for text in ("\n", "\n \t\n\n", "唯一段落"):
            await sender(HarnessEvent("text_delta", "u7", text=text))
        send.assert_not_awaited()
        for kind in ("model_response", "context_compacted"):
            await sender(HarnessEvent(kind, "u7", text="不发送"))
        send.assert_not_awaited()
        for kind in ("answer", "completed", "context_compacted", "compaction_failed"):
            await sender(HarnessEvent(kind, "u7", text="不要重发完整回答"))
        send.assert_awaited_once_with("唯一段落")

    asyncio.run(scenario())
