# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Real graph tests for internal feature discovery, execution and silent abort."""

import asyncio
from dataclasses import replace
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import UsageLimits

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    Conversation,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    business_toolset,
    default_toolset,
)
from qwenbotq.services.contracts import FeatureError, SignResult, TransferResult


def harness_for(stream, dependencies, store=None, **kwargs):
    return AgentHarness(
        models={"test": ModelSpec(FunctionModel(stream_function=stream))},
        deps_type=AgentDependencies,
        dependencies=lambda _: dependencies,
        store=store if store is not None else MemoryConversationStore(),
        toolsets=[default_toolset, business_toolset],
        **kwargs,
    )


def test_natural_language_uses_pre_registered_business_services():
    async def scenario():
        users = AsyncMock()
        users.sign_in.return_value = SignResult(
            already_signed=False, awarded_coins=5, balance=15, expire=date(2027, 1, 2)
        )
        users.transfer.return_value = TransferResult(
            target_id="9", target_nickname="小明", amount=3, balance=12
        )
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            tools = {tool.name for tool in info.function_tools}
            assert {
                "daily_sign_in",
                "transfer_coins",
                "get_user_info",
                "get_coin_ranking",
            } <= tools
            assert "mute_group_member" not in tools
            if step == 1:
                yield {0: DeltaToolCall("daily_sign_in", "{}")}
            elif step == 2:
                yield {
                    0: DeltaToolCall("transfer_coins", '{"target_id":"9","amount":3}')
                }
            else:
                yield "已签到并给小明转了3积分，剩余12积分。"

        harness = harness_for(stream, AgentDependencies("u7", "7", users=users))
        result = await harness.run(
            RunRequest("u7", "7", "test", "帮我签个到，再给小明9转3积分")
        )
        users.sign_in.assert_awaited_once_with()
        users.transfer.assert_awaited_once_with("9", 3)
        assert result.usage.requests == 3 and result.usage.tool_calls == 2
        assert not result.aborted

    asyncio.run(scenario())


@pytest.mark.parametrize("moderate,manage", [(False, False), (True, True)])
def test_tools_are_filtered_by_injected_authority(moderate, manage):
    async def scenario():
        async def stream(messages, info):
            names = {tool.name for tool in info.function_tools}
            assert ("mute_group_member" in names) == moderate
            assert ("kick_group_member" in names) == moderate
            assert ("use_session_agent" in names) == manage
            assert "renew_ai_vip" not in names
            assert "search_galleries" not in names
            assert "bind_daily_partner" not in names
            yield "当前可用工具已检查。"

        dependencies = AgentDependencies(
            "g3",
            "7",
            group=AsyncMock(),
            assistant=AsyncMock(),
            can_moderate=moderate,
            can_manage_session=manage,
        )
        await harness_for(stream, dependencies).run(
            RunRequest("g3", "7", "test", "能做什么")
        )

    asyncio.run(scenario())


def test_business_rejections_return_to_model_without_claiming_success():
    async def scenario():
        users = AsyncMock()
        users.transfer.side_effect = FeatureError("积分不足")
        step = 0

        async def stream(messages, info):
            nonlocal step
            step += 1
            if step == 1:
                yield {
                    0: DeltaToolCall("transfer_coins", '{"target_id":"9","amount":100}')
                }
            else:
                assert any(
                    isinstance(p, ToolReturnPart) and "积分不足" in str(p.content)
                    for p in messages[-1].parts
                )
                yield "积分不足，无法完成转账。"

        result = await harness_for(
            stream, AgentDependencies("u7", "7", users=users)
        ).run(RunRequest("u7", "7", "test", "转账100"))
        assert "无法完成" in result.output
        users.transfer.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("abort_first", [False, True])
def test_abort_ends_in_one_request_skips_sibling_tools_and_preserves_history(
    abort_first,
):
    async def scenario():
        users = AsyncMock()
        store = MemoryConversationStore()
        previous = Conversation([ModelRequest([UserPromptPart("保留这段历史")])], 12)
        await store.save("u7", previous)
        events = []
        requests = 0

        async def stream(messages, info):
            nonlocal requests
            requests += 1
            assert [tool.name for tool in info.output_tools] == ["abort"]
            yield "这段文字和空段落都不应发给QQ用户。\n\n"
            calls = [DeltaToolCall("abort", "{}"), DeltaToolCall("daily_sign_in", "{}")]
            if not abort_first:
                calls.reverse()
            yield dict(enumerate(calls))

        async def collect(event):
            events.append(event)

        harness = harness_for(stream, AgentDependencies("u7", "7", users=users), store)
        result = await harness.run(
            RunRequest("u7", "7", "test", "不小心@了一下"), on_event=collect
        )
        assert requests == 1 and result.aborted
        assert result.output == "" and result.context_tokens == 12
        assert result.messages == tuple(previous.messages)
        assert await store.load("u7") == previous
        assert events[-1].kind == "aborted"
        assert not any(event.kind == "completed" for event in events)
        users.sign_in.assert_not_awaited()

    asyncio.run(scenario())


def test_abort_does_not_require_function_tool_budget():
    async def scenario():
        async def stream(messages, info):
            yield {0: DeltaToolCall("abort", "{}")}

        result = await harness_for(
            stream,
            AgentDependencies("u7", "7"),
            usage_limits=UsageLimits(request_limit=1, tool_calls_limit=0),
        ).run(RunRequest("u7", "7", "test", "误唤醒"))
        assert result.aborted and result.usage.requests == 1

    asyncio.run(scenario())


def test_abort_after_pre_compaction_does_not_migrate_or_save_the_old_conversation():
    async def scenario():
        store = MemoryConversationStore()
        previous = Conversation([ModelRequest([UserPromptPart("历史" * 200)])], 400)
        await store.save("u7", previous)

        def summarize(messages, info):
            return ModelResponse([TextPart("旧摘要")])

        async def stream(messages, info):
            yield {0: DeltaToolCall("abort", "{}")}

        harness = AgentHarness(
            models={
                "test": ModelSpec(
                    FunctionModel(summarize, stream_function=stream), context_length=200
                )
            },
            store=store,
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7"),
        )
        result = await harness.run(RunRequest("u7", "7", "test", "误唤醒"))
        assert result.aborted and result.usage.requests == 2
        assert await store.load("u7") == previous

    asyncio.run(scenario())
