# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Runtime skill discovery and native, budgeted access through the real graph."""

import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import UsageLimits

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    Skill,
    business_toolset,
    load_builtin_skills,
)
from qwenbotq.ai import skills as skill_module
from qwenbotq.services.contracts import SignResult


def harness_for(stream, *, skills=(), users=None, **kwargs):
    return AgentHarness(
        models={"test": ModelSpec(FunctionModel(stream_function=stream))},
        store=MemoryConversationStore(),
        deps_type=AgentDependencies,
        dependencies=lambda _: AgentDependencies("u7", "7", users=users),
        toolsets=[business_toolset],
        skills=skills,
        **kwargs,
    )


def test_builtin_skills_load_independently_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    skills = load_builtin_skills()
    assert {skill.name for skill in skills} == {
        "qq-context",
        "user-economy",
        "search",
        "group-management",
        "assistant-settings",
        "bot-administration",
    }
    assert all(skill.description and skill.content.startswith("# ") for skill in skills)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("use_send_tool", [False, True])
def test_skill_catalog_is_progressive_and_reading_precedes_business_tools(
    use_send_tool,
):
    async def scenario():
        skill = Skill(
            "user-economy",
            "积分和签到流程",
            "# 运行指南\n专用流程正文：先签到，再报告返回余额。",
        )
        users = AsyncMock()
        users.sign_in.return_value = SignResult(
            already_signed=False, awarded_coins=5, balance=15, expire=date(2027, 1, 2)
        )
        step = 0

        async def stream(history, info):
            nonlocal step
            step += 1
            names = {tool.name for tool in info.function_tools}
            assert {"read_skill", "daily_sign_in"} <= names
            assert "mute_group_member" not in names
            assert info.instructions == RunRequest.instructions
            tool = next(
                tool for tool in info.function_tools if tool.name == "read_skill"
            )
            assert "user-economy: 积分和签到流程" in tool.description
            assert "专用流程正文" not in tool.description
            if step == 1:
                yield {0: DeltaToolCall("read_skill", '{"name":"user-economy"}')}
            elif step == 2:
                assert any(
                    isinstance(part, ToolReturnPart)
                    and part.tool_name == "read_skill"
                    and part.content == skill.content
                    for part in history[-1].parts
                )
                users.sign_in.assert_not_awaited()
                yield {0: DeltaToolCall("daily_sign_in", "{}")}
            else:
                yield "签到已完成，余额15积分。"

        harness = harness_for(stream, skills=[skill], users=users)
        result = await harness.run(
            RunRequest("u7", "7", "test", "帮我签到", use_send_tool=use_send_tool)
        )
        assert result.usage.tool_calls == 2 and result.usage.requests == 3
        users.sign_in.assert_awaited_once_with()
        assert all(
            not message.instructions
            for message in result.messages
            if isinstance(message, ModelRequest)
        )

    asyncio.run(scenario())


def test_unknown_skills_and_paths_retry_without_reading_files(monkeypatch):
    async def scenario():
        step = 0

        async def stream(history, info):
            nonlocal step
            step += 1
            if step > 1 and step < 4:
                assert any(
                    isinstance(part, ToolReturnPart) and "未知技能" in str(part.content)
                    for part in history[-1].parts
                )
            if step == 1:
                yield {0: DeltaToolCall("read_skill", '{"name":"../README.md"}')}
            elif step == 2:
                yield {0: DeltaToolCall("read_skill", '{"name":"missing"}')}
            elif step == 3:
                yield {0: DeltaToolCall("read_skill", '{"name":"qq-context"}')}
            else:
                yield "已读取会话说明。"

        def no_resources(*args):
            raise AssertionError("read_skill must only look up loaded skills")

        monkeypatch.setattr(skill_module, "files", no_resources)
        harness = harness_for(
            stream, skills=[Skill("qq-context", "会话", "# 已加载的会话说明")]
        )
        result = await harness.run(RunRequest("u7", "7", "test", "读取说明"))
        assert result.usage.requests == 4 and result.usage.tool_calls == 1

    asyncio.run(scenario())


def test_skill_reading_uses_the_harness_tool_budget():
    async def scenario():
        async def stream(history, info):
            yield {0: DeltaToolCall("read_skill", '{"name":"qq-context"}')}

        harness = harness_for(
            stream,
            skills=[Skill("qq-context", "会话", "# 会话说明")],
            usage_limits=UsageLimits(tool_calls_limit=0),
        )
        with pytest.raises(UsageLimitExceeded):
            await harness.run(RunRequest("u7", "7", "test", "读取说明"))
        assert not (await harness.store.load("u7")).messages

    asyncio.run(scenario())


def test_standalone_harness_has_no_implicit_plugin_skills():
    async def scenario():
        async def stream(history, info):
            assert not info.function_tools
            assert "运行技能" not in info.instructions
            yield "独立运行"

        await harness_for(stream).run(RunRequest("u7", "7", "test", "你好"))

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "text",
    [
        "# 缺少元数据",
        "---\nname: other\ndescription: 会话\n---\n# 会话",
        "---\nname: qq-context\ndescription: 123\n---\n# 会话",
        "---\nname: qq-context\ndescription: 会话\n---\n",
    ],
)
def test_malformed_skill_resources_fail_explicitly(tmp_path, monkeypatch, text):
    directory = tmp_path / "qq-context"
    directory.mkdir()
    (directory / "SKILL.md").write_text(text, encoding="utf-8")
    monkeypatch.setattr(skill_module, "files", lambda _: tmp_path)
    with pytest.raises(ValueError):
        load_builtin_skills()


def test_duplicate_skill_names_are_rejected():
    async def stream(history, info):
        yield "完成"

    skill = Skill("qq-context", "会话", "# 会话说明")
    with pytest.raises(ValueError, match="Duplicate skill name"):
        harness_for(stream, skills=[skill, skill])
