# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Exercise real Pydantic AI graphs without a provider, database or QQ."""

import asyncio
from dataclasses import replace
from collections.abc import Sequence
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    ImageUrl,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserContent,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel as OfflineModel
from pydantic_ai.usage import UsageLimits

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    AgentRequestError,
    Conversation,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    WebSearchResult,
    default_toolset,
)
from qwenbotq.ai.history import decode_history, encode_history, prompt_text


def make_harness(model=None, *, store=None, search=None, **kwargs):
    return AgentHarness(
        models={"test": ModelSpec(model or OfflineModel(custom_output_text="完成"))},
        store=store if store is not None else MemoryConversationStore(),
        deps_type=AgentDependencies,
        dependencies=lambda request: AgentDependencies(
            request.session_id, request.user_id, search
        ),
        toolsets=[default_toolset],
        **kwargs,
    )


def request(prompt: str | Sequence[UserContent] = "你好", session_id="u1", **kwargs):
    return RunRequest(
        session_id=session_id, user_id="1", model="test", prompt=prompt, **kwargs
    )


@pytest.mark.parametrize("signature_first", [False, True])
def test_tool_graph_uses_injected_service_validates_arguments_and_streams_events(
    signature_first,
):
    async def scenario():
        observed = []
        search = AsyncMock()
        search.search.return_value = WebSearchResult()

        async def stream(messages, info):
            observed.append((messages, info))
            schema = info.function_tools[0].parameters_json_schema
            assert schema["properties"]["count"]["maximum"] == 50
            if signature_first:
                yield {1: DeltaThinkingPart(signature="opaque-thinking-signature")}
            yield {1: DeltaThinkingPart(content=f"第{len(observed)}轮")}
            yield {1: DeltaThinkingPart(signature="opaque-thinking-signature")}
            yield {1: DeltaThinkingPart(content="思考")}
            if len(observed) == 1:
                yield {
                    0: DeltaToolCall(
                        "web_search",
                        '{"query":"QwenBotQ","count":51}',
                        tool_call_id="bad",
                    )
                }
            elif len(observed) == 2:
                assert any(
                    isinstance(part, ToolReturnPart) and part.retry is not None
                    for part in messages[-1].parts
                )
                yield {
                    0: DeltaToolCall(
                        "web_search",
                        '{"query":"Qwen',
                        tool_call_id="good",
                    )
                }
                yield {0: DeltaToolCall(json_args='BotQ","count":2}')}
            else:
                assert any(
                    isinstance(part, ToolReturnPart) for part in messages[-1].parts
                )
                yield "找到资料。"
                yield "\n\n回答。"

        harness = make_harness(FunctionModel(stream_function=stream), search=search)
        events = []

        async def collect(event):
            events.append(event)

        result = await harness.run(request(), on_event=collect)
        assert result.output == "找到资料。\n\n回答。"
        search.search.assert_awaited_once_with(
            "QwenBotQ", freshness="noLimit", include="", exclude="", count=2
        )
        assert result.usage.requests == 3
        assert result.usage.tool_calls == 1
        assert result.usage.total_tokens > 0
        assert (
            "".join(e.text for e in events if e.kind == "text_delta") == result.output
        )
        assert [e.step for e in events if e.kind == "model_request"] == [1, 2, 3]
        reasoning = [e for e in events if e.kind == "reasoning_delta"]
        assert "".join(e.text for e in reasoning) == "第1轮思考第2轮思考第3轮思考"
        assert [e.step for e in reasoning] == [1, 1, 2, 2, 3, 3]
        calls = [e for e in events if e.kind == "tool_call"]
        assert [(e.tool_name, e.tool_call_id, e.text) for e in calls] == [
            ("web_search", "bad", '{"query":"QwenBotQ","count":51}'),
            ("web_search", "good", '{"query":"QwenBotQ","count":2}'),
        ]
        assert events[-1].kind == "completed"
        stored = await harness.store.load("u1")
        assert len(stored.messages) == 6
        assert len(decode_history(encode_history(stored.messages), "pydantic-ai")) == 6
        await harness.aclose()

    asyncio.run(scenario())


def test_unconfigured_tools_are_hidden_and_current_instructions_replace_old_ones():
    async def scenario():
        seen = []

        async def stream(messages, info):
            assert info.function_tools == []
            seen.append(info.instructions)
            assert all(
                not isinstance(p, SystemPromptPart) for m in messages for p in m.parts
            )
            yield "答复"

        harness = make_harness(FunctionModel(stream_function=stream))
        await harness.run(request(instructions="旧提示"))
        await harness.run(request(instructions="新提示"))
        assert seen == ["旧提示", "新提示"]
        history = await harness.store.load("u1")
        assert len(history.messages) == 4
        assert all(
            not m.instructions for m in history.messages if isinstance(m, ModelRequest)
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "limits", [UsageLimits(request_limit=1), UsageLimits(tool_calls_limit=0)]
)
def test_limits_stop_graph_without_persisting_partial_turns(limits):
    async def scenario():
        service = AsyncMock()
        service.search.return_value = WebSearchResult()
        harness = make_harness(
            OfflineModel(custom_output_text="答案"), search=service, usage_limits=limits
        )
        with pytest.raises(UsageLimitExceeded):
            await harness.run(request())
        assert not (await harness.store.load("u1")).messages
        if limits.tool_calls_limit == 0:
            service.search.assert_not_awaited()

    asyncio.run(scenario())


def test_session_ordering_other_sessions_and_clear_share_the_same_barrier():
    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        inputs = []

        async def stream(messages, info):
            prompt = prompt_text(messages[-1].parts[0].content)
            inputs.append((prompt, len(messages)))
            if prompt == "first":
                started.set()
                await release.wait()
            yield prompt + " done"

        harness = make_harness(FunctionModel(stream_function=stream))
        first = asyncio.create_task(harness.run(request("first")))
        await asyncio.wait_for(started.wait(), 2)
        second = asyncio.create_task(harness.run(request("second")))
        clear = asyncio.create_task(harness.clear("u1"))
        other = await harness.run(request("other", session_id="u2"))
        assert other.output == "other done"
        assert not second.done() and not clear.done()
        release.set()
        await asyncio.gather(first, second, clear)
        assert inputs == [("first", 1), ("other", 1), ("second", 3)]
        assert not (await harness.store.load("u1")).messages
        assert (await harness.store.load("u2")).messages

    asyncio.run(scenario())


def test_deadline_and_shutdown_cancel_work_without_saving():
    async def scenario():
        started = asyncio.Event()

        async def stream(messages, info):
            started.set()
            await asyncio.Event().wait()
            yield "unreachable"

        model = FunctionModel(stream_function=stream)
        harness = make_harness(model, timeout_seconds=0.05)
        with pytest.raises(TimeoutError):
            await harness.run(request())
        assert not (await harness.store.load("u1")).messages
        started.clear()
        harness = make_harness(model)
        task = asyncio.create_task(harness.run(request()))
        await asyncio.wait_for(started.wait(), 2)
        await harness.aclose()
        assert task.cancelled()
        assert not (await harness.store.load("u1")).messages
        with pytest.raises(RuntimeError, match="closed"):
            await harness.run(request())

    asyncio.run(scenario())


def test_tool_deadline_applies_to_injected_toolsets():
    async def scenario():
        cancelled = asyncio.Event()

        class SlowSearch:
            async def search(self, *args, **kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

        harness = make_harness(search=SlowSearch(), tool_timeout_seconds=0.02)
        with pytest.raises(TimeoutError):
            await harness.run(request())
        assert cancelled.is_set()
        assert not (await harness.store.load("u1")).messages

    asyncio.run(scenario())


@pytest.mark.parametrize("fail_summary", [False, True])
def test_compaction_preserves_committed_answer_on_failure(fail_summary):
    async def scenario():
        async def stream(messages, info):
            yield "详细回答" * 50

        def summarize(messages, info):
            assert info.function_tools == []
            if fail_summary:
                raise ValueError("summary unavailable")
            return ModelResponse([TextPart("摘要")])

        harness = make_harness(
            FunctionModel(summarize, stream_function=stream), summarize_threshold=0.001
        )
        events = []

        async def collect(event):
            events.append(event.kind)

        result = await harness.run(request(), on_event=collect)
        saved = await harness.store.load("u1")
        assert result.output == "详细回答" * 50
        assert result.summarized is not fail_summary
        assert ("compaction_failed" if fail_summary else "context_compacted") in events
        assert events[-1] == "completed"
        assert len(saved.messages) == (2 if fail_summary else 1)
        assert result.messages == tuple(saved.messages)
        assert result.usage.requests == (1 if fail_summary else 2)
        if not fail_summary:
            part = saved.messages[0].parts[0]
            assert isinstance(part, UserPromptPart)
            assert "摘要" in prompt_text(part.content)

    asyncio.run(scenario())


def test_request_policies_and_oversized_inputs_do_not_write():
    async def scenario():
        harness = make_harness()
        harness.models["test"] = replace(harness.models["test"], context_length=30)
        for invalid in [
            request(session_id="g1", unsafe=True),
            replace(request(), model="missing"),
            request(prompt=["描述", ImageUrl("https://example.com/image.jpg")]),
            request(prompt="x" * 100),
        ]:
            with pytest.raises(AgentRequestError):
                await harness.run(invalid)
        assert not (await harness.store.load("u1")).messages

    asyncio.run(scenario())


def test_legacy_history_preserves_images_and_tool_results_and_round_trips():
    legacy = [
        {"role": "system", "content": "旧系统提示"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "帮我查"},
                {
                    "type": "image_url",
                    "image_url": {"url": "https://example.com/a.jpg"},
                },
            ],
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "function": {"name": "web_search", "arguments": '{"query":"test"}'},
                },
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": '{"pages": []}'},
        {"role": "assistant", "content": "已查到"},
    ]
    messages = decode_history(legacy)
    assert len(messages) == 4
    assert isinstance(messages[0], ModelRequest)
    assert isinstance(messages[0].parts[0], UserPromptPart)
    assert isinstance(messages[0].parts[0].content[1], ImageUrl)
    assert isinstance(messages[1].parts[0], ToolCallPart)
    assert isinstance(messages[2].parts[0], ToolReturnPart)
    assert messages[2].parts[0].tool_name == "web_search"
    assert messages[2].parts[0].tool_call_id == "call_1"
    assert decode_history(encode_history(messages), "pydantic-ai") == messages
    with pytest.raises(ValueError, match="matching tool name"):
        decode_history([{"role": "tool", "tool_call_id": "missing"}])


def test_memory_store_does_not_share_mutable_history():
    async def scenario():
        store = MemoryConversationStore()
        original = Conversation([ModelRequest([UserPromptPart("保留")])])
        await store.save("u1", original)
        original.messages.clear()
        loaded = await store.load("u1")
        loaded.messages.clear()
        assert (await store.load("u1")).messages

    asyncio.run(scenario())


def test_failure_after_streaming_keeps_the_previous_turn_intact():
    async def scenario():
        store = MemoryConversationStore()
        previous = Conversation([ModelRequest([UserPromptPart("保留的历史")])], 10)
        await store.save("u1", previous)
        events = []

        async def stream(messages, info):
            yield "部分输出"
            raise ConnectionError("provider disconnected")

        async def collect(event):
            events.append(event.kind)

        harness = make_harness(FunctionModel(stream_function=stream), store=store)
        with pytest.raises(ConnectionError):
            await harness.run(request(), on_event=collect)
        assert "text_delta" in events and "completed" not in events
        assert await store.load("u1") == previous

    asyncio.run(scenario())


def test_pre_generation_compaction_shares_request_budget():
    async def scenario():
        store = MemoryConversationStore()
        previous = Conversation([ModelRequest([UserPromptPart("历史" * 300)])])
        await store.save("u1", previous)

        def summarize(messages, info):
            return ModelResponse([TextPart("摘要")])

        async def stream(messages, info):
            assert len(messages) == 1
            assert any(
                "摘要" in prompt_text(p.content)
                for p in messages[0].parts
                if isinstance(p, UserPromptPart)
            )
            yield "继续回答"

        harness = make_harness(
            FunctionModel(summarize, stream_function=stream),
            store=store,
            usage_limits=UsageLimits(request_limit=1),
        )
        harness.models["test"] = replace(harness.models["test"], context_length=300)
        with pytest.raises(UsageLimitExceeded):
            await harness.run(request())
        assert await store.load("u1") == previous
        harness.usage_limits = UsageLimits(request_limit=3)
        result = await harness.run(request())
        assert result.summarized
        assert result.usage.requests == 2
        assert result.output == "继续回答"

    asyncio.run(scenario())
