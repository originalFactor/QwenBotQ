# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Tool registration policies never modify caller system instructions."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.native_tools import WebSearchTool

from config.ai import AgentLike, DefaultPromptsConfig
from config.loader import defaults_for, fill_missing
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    AgentRequestError,
    HarnessContext,
    InvocationContext,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    Skill,
    business_toolset,
    default_toolset,
)
from qwenbotq.services.contracts import SentMessage


def test_tool_registration_defaults_validation_and_legacy_config():
    assert AgentLike(prompt="旧配置").register_tools is True
    assert RunRequest("u7", "7", "test", "问题").register_tools is True
    for legacy, enabled in (("before", True), ("after", True), ("none", False)):
        agent = AgentLike.model_validate(
            {"prompt": "提示词", "prompt_injection": legacy}
        )
        assert agent.register_tools is enabled
        assert AgentLike.model_validate(agent.model_dump()) == agent
        assert "prompt_injection" not in agent.model_dump()
    assert AgentLike.model_validate(
        {"prompt": "p", "register_tools": True, "prompt_injection": "none"}
    ).register_tools
    for bad in (
        {"register_tools": "invalid"},
        {"tool_overrides": {"send": "False"}},
        {"tool_overrides": {"bad.name": False}},
    ):
        with pytest.raises(ValidationError):
            AgentLike.model_validate({"prompt": "p", **bad})
    prompts = {
        "default": {"prompt": "旧配置"},
        "unsafe": {"prompt": "旧配置", "prompt_injection": "none"},
    }
    assert fill_missing(DefaultPromptsConfig, prompts)
    assert prompts["default"]["register_tools"] is True
    assert "register_tools" not in prompts["unsafe"]
    unsafe = DefaultPromptsConfig.model_validate(prompts).unsafe
    assert unsafe is not None and not unsafe.register_tools
    assert prompts["unsafe"]["tool_overrides"] == {}
    assert "prompt_injection" not in defaults_for(AgentLike)


def test_each_tool_is_filtered_per_run_without_system_prompt_injection():
    async def scenario():
        service = AsyncMock()
        service.send.return_value = SentMessage(message_id=90)
        context = HarnessContext("u7", "7", InvocationContext("100", message_id=50))
        policy = {}
        enabled = True
        use_send = True
        expected = {
            "send",
            "get_message",
            "get_recent_messages",
            "get_context",
            "read_skill",
            "web_search",
            "text_search",
            "image_search",
            "web_fetch",
        }

        async def stream(history, info):
            assert info.instructions == "调用方唯一的系统提示词"
            names = {tool.name for tool in info.function_tools}
            assert names == {
                name
                for name in expected
                if enabled and policy.get(name, True) and (name != "send" or use_send)
            }
            assert {tool.name for tool in info.output_tools} == (
                {"abort"} if enabled and policy.get("abort", True) else set()
            )
            if "read_skill" in names:
                definition = next(
                    tool for tool in info.function_tools if tool.name == "read_skill"
                )
                assert "context-guide: 按需理解会话" in definition.description
                assert "技能正文不预先发送" not in definition.description
            if "send" in names and not any(
                isinstance(part, ToolReturnPart) and part.tool_name == "send"
                for part in history[-1].parts
            ):
                yield {0: DeltaToolCall("send", '{"text":"完成"}')}
            else:
                yield "完成"

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda request: AgentDependencies(
                request.session_id,
                request.user_id,
                service,
                messages=service,
                deepseek_search=service,
                fetch=service,
                invocation=request.context,
            ),
            toolsets=[business_toolset, default_toolset],
            skills=[Skill("context-guide", "按需理解会话", "# 技能正文不预先发送")],
        )
        try:
            cases = [(True, True, {})]
            cases += [(True, True, {name: False}) for name in expected | {"abort"}]
            cases += [
                (False, True, {"send": True}),
                (True, False, {"send": True}),
                (True, True, {}),
            ]
            for enabled, use_send, policy in cases:
                await harness.bind(context).run(
                    "问题",
                    model="test",
                    instructions="调用方唯一的系统提示词",
                    register_tools=enabled,
                    use_send_tool=use_send,
                    tool_overrides=policy,
                )
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_disabled_tools_cannot_execute_even_when_the_model_attempts_a_call():
    async def scenario():
        service = AsyncMock()
        step = 0

        async def stream(history, info):
            nonlocal step
            step += 1
            assert "get_recent_messages" not in {
                tool.name for tool in info.function_tools
            }
            if step == 1:
                yield {0: DeltaToolCall("get_recent_messages", '{"count":2}')}
            else:
                assert any(
                    isinstance(part, ToolReturnPart) and part.retry is not None
                    for part in history[-1].parts
                )
                yield "工具已关闭"

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7", messages=service),
            toolsets=[business_toolset],
        )
        try:
            await harness.run(
                RunRequest(
                    "u7",
                    "7",
                    "test",
                    "查询",
                    tool_overrides={"get_recent_messages": False, "send": False},
                )
            )
            service.recent_messages.assert_not_awaited()
            service.send.assert_not_awaited()
        finally:
            await harness.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "registered,overrides,expected",
    [
        (True, {}, True),
        (True, {"native:web_search": False}, False),
        (False, {"native:web_search": True}, False),
    ],
)
def test_native_model_tools_follow_registration_policy(registered, overrides, expected):
    async def scenario():
        async def stream(history, info):
            assert bool(info.model_request_parameters.native_tools) is expected
            yield "完成"

        harness = AgentHarness(
            models={
                "test": ModelSpec(
                    FunctionModel(stream_function=stream),
                    native_tools=(WebSearchTool(),),
                )
            },
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7"),
        )
        try:
            await harness.run(
                RunRequest(
                    "u7",
                    "7",
                    "test",
                    "查询",
                    register_tools=registered,
                    tool_overrides=overrides,
                )
            )
        finally:
            await harness.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "options",
    [
        {"register_tools": "False"},
        {"tool_overrides": {"send": "False"}},
        {"tool_overrides": {"": False}},
    ],
)
def test_direct_requests_validate_tool_policy(options):
    async def scenario():
        harness = AgentHarness(
            models={},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7"),
        )
        with pytest.raises(AgentRequestError, match="register_tools|tool_overrides"):
            await harness.run(RunRequest("u7", "7", "test", "问题", **options))

    asyncio.run(scenario())
