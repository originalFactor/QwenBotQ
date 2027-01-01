# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Native context injection, target schemas and per-invocation binding."""

import asyncio
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic_ai import RunContext
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel as OfflineModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    AgentRequestError,
    HarnessContext,
    InvocationContext,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    business_toolset,
)
from qwenbotq.services.contracts import ChatMessage


def test_bound_context_reaches_tools_and_is_isolated_across_users_and_sessions():
    async def scenario():
        tools = FunctionToolset[AgentDependencies]()
        contexts = {}
        requests = []
        released = []
        both_started = asyncio.Event()

        @tools.tool
        async def inspect_context(ctx: RunContext[AgentDependencies]) -> str:
            """读取当前请求的身份，无须模型提供任何上下文参数。"""
            before = ctx.deps.context
            contexts[before.user_id] = before
            if before.user_id in {"7", "8"}:
                if len(contexts) == 2:
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), timeout=5)
            assert ctx.deps.context == before
            return before.user_id

        async def stream(messages, info):
            tool = info.function_tools[0]
            assert tool.parameters_json_schema["properties"] == {}
            if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
                yield "已取得本轮身份"
            else:
                yield {0: DeltaToolCall("inspect_context", "{}")}

        def dependencies(request):
            requests.append(request)
            return AgentDependencies(
                request.session_id, request.user_id, invocation=request.context
            )

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=dependencies,
            release_dependencies=released.append,
            toolsets=[tools],
        )
        anchor = ChatMessage(
            message_id=40, sender_id="7", time=datetime.now(timezone.utc), text="群消息"
        )
        quote = anchor.model_copy(update={"message_id": 39, "sender_id": "9"})
        group = HarnessContext(
            "g3",
            "7",
            InvocationContext(
                "100",
                is_group_admin=True,
                message_id=40,
                reply_id=39,
                message_anchor=anchor,
                quoted_message=quote,
            ),
        )
        private = HarnessContext(
            "u8", "8", InvocationContext("200", is_superuser=True, message_id=50)
        )
        group_runner = harness.bind(group)
        events = []

        async def observe(event):
            events.append(event)

        try:
            results = await asyncio.gather(
                group_runner.run("群请求", model="test", on_event=observe),
                harness.bind(private).run("私聊请求", model="test"),
            )
            assert all(result.usage.tool_calls == 1 for result in results)
            assert contexts == {"7": group, "8": private}
            assert contexts["7"].group_id == "3"
            assert contexts["7"].message_anchor is anchor
            assert contexts["7"].quoted_message is quote
            assert contexts["7"].reply_id == 39
            assert contexts["7"].is_group_admin
            assert not contexts["7"].is_superuser
            assert contexts["8"].group_id is None
            assert contexts["8"].is_superuser and contexts["8"].bot_id == "200"
            assert all(event.session_id == "g3" for event in events)
            assert events[-1].kind == "completed"

            # The same group has shared history but each caller gets a fresh identity.
            next_context = HarnessContext("g3", "9", InvocationContext("100"))
            await harness.bind(next_context).run("另一位群成员", model="test")
            assert contexts["9"] == next_context
            assert not contexts["9"].is_group_admin
            assert contexts["9"].reply_id is None
            assert group_runner.context == group
            assert len(requests) == len(released) == 3
            assert {
                request.user_id: request.harness_context for request in requests
            } == {deps.user_id: deps.context for deps in released}
            with pytest.raises(FrozenInstanceError):
                setattr(group_runner, "context", private)
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_native_tool_rejects_model_supplied_identity_and_uses_injected_scope():
    async def scenario():
        tools = FunctionToolset[AgentDependencies]()
        observed = []
        calls = 0

        @tools.tool
        async def current_user(ctx: RunContext[AgentDependencies]) -> str:
            """取得实际调用者。"""
            observed.append(ctx.deps.context)
            return ctx.deps.context.user_id

        async def stream(messages, info):
            nonlocal calls
            calls += 1
            schema = info.function_tools[0].parameters_json_schema
            assert schema["properties"] == {}
            assert schema["additionalProperties"] is False
            if calls == 1:
                yield {
                    0: DeltaToolCall(
                        "current_user", '{"user_id":"999","group_id":"999"}'
                    )
                }
            elif calls == 2:
                assert observed == []
                assert any(
                    isinstance(part, ToolReturnPart) and part.retry is not None
                    for part in messages[-1].parts
                )
                yield {0: DeltaToolCall("current_user", "{}")}
            else:
                yield "完成"

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda request: AgentDependencies(
                request.session_id, request.user_id, invocation=request.context
            ),
            toolsets=[tools],
        )
        context = HarnessContext("g3", "7", InvocationContext("100"))
        try:
            result = await harness.bind(context).run("查询我自己", model="test")
            assert result.usage.tool_calls == 1 and calls == 3
            assert observed == [context]
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_business_schemas_expose_operation_targets_without_current_scope_arguments():
    async def scenario():
        port = AsyncMock()
        deps = AgentDependencies(
            "g3",
            "7",
            users=port,
            group=port,
            assistant=port,
            messages=port,
            admin=port,
            can_moderate=True,
            can_manage_session=True,
            recalls_available=True,
        )
        tools = await business_toolset.get_tools(
            RunContext(deps=deps, model=OfflineModel(), usage=RunUsage())
        )
        for name, expected in {
            "send": {"text", "reply_to"},
            "daily_sign_in": set(),
            "get_coin_ranking": set(),
            "find_group_members": {"query"},
            "get_recent_messages": {"count"},
            "get_session_info": set(),
            "transfer_coins": {"target_id", "amount"},
            "mute_group_member": {"user_id", "seconds"},
            "get_user_info": {"user_id"},
            "renew_ai_vip": {"session_id", "days"},
            "set_group_unsafe": {"session_id", "enabled"},
        }.items():
            schema = tools[name].tool_def.parameters_json_schema
            assert set(schema["properties"]) == expected
            assert schema["additionalProperties"] is False

    asyncio.run(scenario())


def test_bound_run_forwards_options_and_preserves_existing_validation():
    async def scenario():
        requests = []

        def dependencies(request):
            requests.append(request)
            return AgentDependencies(request.session_id, request.user_id)

        harness = AgentHarness(
            models={
                "test": ModelSpec(
                    OfflineModel(call_tools=[], custom_output_text="完成")
                )
            },
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=dependencies,
        )
        context = HarnessContext("u7", "7")
        settings: ModelSettings = {"temperature": 0.2}
        try:
            await harness.bind(context).run(
                ["问题"],
                model="test",
                instructions="提示词",
                model_settings=settings,
                unsafe=True,
                use_send_tool=False,
                prompt_injection="after",
            )
            request = requests[0]
            assert request.harness_context == context
            assert request.prompt == ["问题"] and request.instructions == "提示词"
            assert (
                request.model_settings == settings
                and request.model_settings is not settings
            )
            assert request.unsafe and not request.use_send_tool
            assert request.prompt_injection == "after"
            assert context.bot_id is None and context.message_id is None
            assert context.message_anchor is None and context.quoted_message is None
            assert not context.is_superuser and not context.is_group_admin
            with pytest.raises(AgentRequestError, match="unsafe 使用授权"):
                await harness.bind(replace(context, session_id="g3")).run(
                    "群请求", model="test", unsafe=True
                )
            # Existing direct requests continue to use the same execution path.
            await harness.run(RunRequest("u7", "7", "test", "旧接口"))
            assert len(requests) == 2
        finally:
            await harness.aclose()

    asyncio.run(scenario())
