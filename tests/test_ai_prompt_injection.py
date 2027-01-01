# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Prompt placement and the tools that depend on injected interaction rules."""

import asyncio
from typing import cast
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from config.ai import AgentLike, DefaultPromptsConfig
from config.loader import fill_missing
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    AgentRequestError,
    MemoryConversationStore,
    ModelSpec,
    PromptInjection,
    RunRequest,
    Skill,
    business_toolset,
)
from qwenbotq.services.contracts import SentMessage


def test_prompt_injection_defaults_validation_and_config_completion():
    assert AgentLike(prompt="旧配置").prompt_injection == "before"
    assert RunRequest("u7", "7", "test", "问题").prompt_injection == "before"
    for placement in ("before", "after", "none"):
        agent = AgentLike.model_validate(
            {"prompt": "用户提示词", "prompt_injection": placement}
        )
        assert (
            AgentLike.model_validate(agent.model_dump()).prompt_injection == placement
        )
    with pytest.raises(ValidationError):
        AgentLike.model_validate(
            {"prompt": "用户提示词", "prompt_injection": "invalid"}
        )
    prompts = {
        "default": {"prompt": "旧配置"},
        "unsafe": {"prompt": "用户提示词", "prompt_injection": "none"},
    }
    assert fill_missing(DefaultPromptsConfig, prompts)
    assert prompts["default"]["prompt_injection"] == "before"
    assert prompts["unsafe"]["prompt_injection"] == "none"


@pytest.mark.parametrize("use_send_tool", [True, False])
def test_prompt_placement_switches_special_tools_without_mutating_shared_tools(
    use_send_tool,
):
    async def scenario():
        messages = AsyncMock()
        messages.recent_messages.return_value = []
        messages.send.return_value = SentMessage(message_id=90)
        placement: PromptInjection = "before"
        custom = "用户系统提示词：自定义角色与回复风格。"

        async def stream(history, info):
            names = {tool.name for tool in info.function_tools}
            assert {"get_message", "get_recent_messages"} <= names
            assert ("send" in names) == (use_send_tool and placement != "none")
            assert ("read_skill" in names) == (placement != "none")
            assert {tool.name for tool in info.output_tools} == (
                set() if placement == "none" else {"abort"}
            )
            if placement == "none":
                assert info.instructions == custom
            else:
                assert "context-guide: 需要了解会话时阅读" in info.instructions
                assert "技能正文只按需读取" not in info.instructions
                if use_send_tool:
                    assert "必须使用 send 工具与用户交互" in info.instructions
                    assert "用户看不到正文或最终回答" in info.instructions
                    assert "通过真实的 send 工具调用发出" in info.instructions
                    send_tool = next(
                        tool for tool in info.function_tools if tool.name == "send"
                    )
                    assert "唯一通道" in send_tool.description
                else:
                    assert "必须使用 send 工具与用户交互" not in info.instructions
                assert (
                    info.instructions.index("交互指引")
                    < info.instructions.index(custom)
                ) == (placement == "before")
                assert (
                    info.instructions.index("context-guide:")
                    < info.instructions.index(custom)
                ) == (placement == "before")
            if isinstance(history[-1], ModelRequest) and any(
                isinstance(part, ToolReturnPart) for part in history[-1].parts
            ):
                if (
                    use_send_tool
                    and placement != "none"
                    and any(
                        isinstance(part, ToolReturnPart)
                        and part.tool_name == "get_recent_messages"
                        for part in history[-1].parts
                    )
                ):
                    yield {0: DeltaToolCall("send", '{"text":"查询完成"}')}
                else:
                    yield "查询完成"
            else:
                yield {0: DeltaToolCall("get_recent_messages", '{"count":2}')}

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda _: AgentDependencies("u7", "7", messages=messages),
            toolsets=[business_toolset],
            skills=[
                Skill("context-guide", "需要了解会话时阅读", "# 技能正文只按需读取")
            ],
        )
        try:
            # Reuse one harness, including toggling back from an uninjected turn.
            for placement in ("before", "none", "after", "none", "before"):
                request = RunRequest(
                    "u7",
                    "7",
                    "test",
                    "查看会话记录",
                    instructions=custom,
                    use_send_tool=use_send_tool,
                    prompt_injection=placement,
                )
                assert request.send_tool_enabled == (
                    use_send_tool and placement != "none"
                )
                result = await harness.run(request)
                assert result.output == "查询完成"
                assert result.usage.tool_calls == 1 + int(request.send_tool_enabled)
            assert messages.recent_messages.await_count == 5
            assert messages.send.await_count == (3 if use_send_tool else 0)
            assert all(
                not message.instructions
                for message in result.messages
                if isinstance(message, ModelRequest)
            )
            with pytest.raises(AgentRequestError, match="prompt_injection"):
                await harness.run(
                    RunRequest(
                        "u7",
                        "7",
                        "test",
                        "无效设置",
                        prompt_injection=cast(PromptInjection, "invalid"),
                    )
                )
        finally:
            await harness.aclose()

    asyncio.run(scenario())
