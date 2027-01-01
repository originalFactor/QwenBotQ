# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Output limits reserve input space on every native model request."""

import asyncio

from pydantic_ai import RunContext
from pydantic_ai.messages import ModelResponse, TextPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from config.ai import LLMModelConfig
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
)
from qwenbotq.models_dev import merge_model_metadata


def test_equal_context_and_output_metadata_remains_a_valid_model_ceiling():
    model = LLMModelConfig(api_id="test", model_id="test")
    updated = merge_model_metadata(
        model, {"limit": {"context": 163840, "output": 163840}}
    )
    assert updated is not None
    assert updated.context_length == updated.max_tokens == 163840
    assert model.max_tokens is None and model.context_length is None


def test_output_budget_recalculates_after_tool_results_and_for_new_turns():
    async def scenario():
        tools = FunctionToolset[AgentDependencies]()
        limits = []

        @tools.tool
        async def read_data(ctx: RunContext[AgentDependencies]) -> str:
            """读取较长的业务结果，检验后续请求会为此保留输入空间。"""
            return "长结果" * 500

        async def stream(messages, info):
            assert info.model_settings is not None
            limits.append(info.model_settings["max_tokens"])
            if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
                yield "完成"
            else:
                yield {0: DeltaToolCall("read_data", "{}")}

        model = ModelSpec(
            FunctionModel(stream_function=stream), context_length=8192, max_tokens=8192
        )
        harness = AgentHarness(
            models={"test": model},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda request: AgentDependencies(
                request.session_id, request.user_id
            ),
            toolsets=[tools],
        )
        try:
            for session in ("u1", "u2"):
                result = await harness.run(
                    RunRequest(session, session[1:], "test", "读取数据")
                )
                assert result.usage.requests == 2 and result.usage.tool_calls == 1
            assert 0 < limits[1] < limits[0] < 8192
            assert limits[2:] == limits[:2]
            assert model.max_tokens == model.context_length == 8192
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_system_prompt_and_tool_schema_are_reserved_and_settings_are_not_modified():
    async def scenario():
        limits = []
        tools = FunctionToolset[AgentDependencies]()

        @tools.tool
        async def unused_tool(ctx: RunContext[AgentDependencies], query: str) -> str:
            """提供具有非空 schema 和描述的工具，不执行它也应预留参数说明的空间。"""
            raise AssertionError("not called")

        async def stream(messages, info):
            limits.append(info.model_settings["max_tokens"])
            yield "完成"

        model = ModelSpec(
            FunctionModel(stream_function=stream), context_length=8192, max_tokens=8192
        )
        for toolsets, instructions in (
            ([], "短提示"),
            ([], "很长的系统提示词" * 100),
            ([tools], "短提示"),
        ):
            harness = AgentHarness(
                models={"test": model},
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda request: AgentDependencies(
                    request.session_id, request.user_id
                ),
                toolsets=toolsets,
            )
            request = RunRequest(
                "u1",
                "1",
                "test",
                "问题",
                instructions=instructions,
                model_settings={"max_tokens": 163840},
            )
            try:
                await harness.run(request)
                assert request.model_settings == {"max_tokens": 163840}
            finally:
                await harness.aclose()
        assert limits[1] < limits[0]
        assert limits[2] < limits[0]
        assert all(0 < limit < 8192 for limit in limits)

    asyncio.run(scenario())


def test_summary_request_uses_the_same_output_budget():
    async def scenario():
        summary_limit = None

        async def stream(messages, info):
            yield "回答" * 100

        def summarize(messages, info):
            nonlocal summary_limit
            summary_limit = info.model_settings["max_tokens"]
            assert info.function_tools == []
            return ModelResponse([TextPart("摘要")])

        harness = AgentHarness(
            models={
                "test": ModelSpec(
                    FunctionModel(summarize, stream_function=stream),
                    context_length=2048,
                    max_tokens=2048,
                )
            },
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda request: AgentDependencies(
                request.session_id, request.user_id
            ),
            summarize_threshold=0.001,
        )
        try:
            result = await harness.run(RunRequest("u1", "1", "test", "提问"))
            assert result.summarized
            assert summary_limit is not None and 0 < summary_limit < 2048
        finally:
            await harness.aclose()

    asyncio.run(scenario())
