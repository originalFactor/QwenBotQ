# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Offline Search/Fetch contracts, native tool filtering and execution budgets."""

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx2 import AsyncClient, HTTPStatusError, MockTransport, Response
from pydantic import ValidationError
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import UsageLimits

from config.ai import LLMConfig, LLMModelConfig, LLMToolsConfig
from config.loader import fill_missing
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    DeepSeekWebClient,
    FetchResult,
    ImageRegion,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
    SearchImageInput,
    default_toolset,
)


def test_config_defaults_and_completion_are_opt_in():
    model: dict[str, Any] = {"api_id": "test", "model_id": "test"}
    assert fill_missing(LLMModelConfig, model)
    assert model["protocol"] == "chat" and model["server_tools"] == []
    assert LLMToolsConfig().deepseek is None
    config = LLMConfig.model_validate(
        dict(
            apis={"test": {"base": "https://example.com/v1", "token": "test"}},
            models={"test": model},
        )
    )
    assert config.apis["test"].provider == "openai"
    model["server_tools"] = ["deepseek_web_search"]
    enabled = LLMConfig.model_validate(dict(apis=config.apis, models={"test": model}))
    assert enabled.apis["test"].provider == "openai"
    assert enabled.models["test"].server_tools == ["deepseek_web_search"]
    with pytest.raises(ValidationError):
        LLMModelConfig(**{**model, "server_tools": ["unknown"]})


def test_text_search_and_fetch_wire_contract():
    async def scenario():
        bodies = []

        def serve(request):
            assert request.headers["authorization"] == "Bearer test-secret"
            assert request.headers["content-type"] == "application/json"
            body = json.loads(request.content)
            bodies.append(body)
            if request.url.path == "/v1/tools/fetch":
                assert body == {"url": "https://example.com/article?a=1&b=2"}
                return Response(200, json={"title": "文章", "content": "# 正文"})
            assert request.url.path == "/v1/tools/search"
            return Response(
                200,
                json={
                    "type": "text",
                    "results": [
                        {
                            "title": "标题",
                            "url": "https://example.com/article",
                            "snippet": "短摘要",
                            "summary": "长摘要",
                            "content": "正文",
                            "rerank_score": 2.4,
                            "authority": 3,
                            "site_name": None,
                            "site_icon": None,
                            "date": "2026-06-01T08:00:00+08:00",
                        }
                    ],
                },
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            web = DeepSeekWebClient(http, "https://api.example.com/v1/", "test-secret")
            assert "test-secret" not in repr(web)
            result = await web.text_search(
                "资料 site:example.com after:2026",
                count=2,
                ori_question="查询资料",
                localization="203.0.113.1",
                need_content=True,
            )
            assert bodies[0] == {
                "type": "text",
                "query": "资料 site:example.com after:2026",
                "count": 2,
                "ori_question": "查询资料",
                "localization": "203.0.113.1",
                "need_content": True,
            }
            assert result.results[0].content == "正文"
            assert result.results[0].authority == 3
            assert result.results[0].date == "2026-06-01T08:00:00+08:00"
            page = await web.fetch("https://example.com/article?a=1&b=2")
            assert page == FetchResult(title="文章", content="# 正文")
            assert not http.is_closed

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["text", "url", "base64"])
def test_image_search_modes_and_mixed_content(source):
    async def scenario():
        signed_url = "https://images.example.com/image/token?sign=a%2Fb+Cd"

        def serve(request):
            body = json.loads(request.content)
            assert request.url.path == "/compatible/tools/search"
            assert body["need_content"] is True
            if source == "text":
                assert body["type"] == "text_to_image" and "image" not in body
            else:
                assert body["type"] == "image_to_image"
                assert body["image"] == {
                    source: (
                        "https://example.com/input.png" if source == "url" else "YWJj"
                    ),
                    "region": {"x_min": 0.1, "y_min": 0.0, "x_max": 0.9, "y_max": 1.0},
                }
            return Response(
                200,
                json={
                    "type": body["type"],
                    "results": [
                        {
                            "title": "海报",
                            "url": "https://example.com/source",
                            "image": {"url": signed_url, "thumbnail_url": None},
                            "content": [
                                {"type": "text", "text": "图片介绍"},
                                {
                                    "type": "image",
                                    "img_url": signed_url,
                                    "img_alt": "海报",
                                },
                            ],
                        }
                    ],
                },
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            web = DeepSeekWebClient(http, "https://example.com/compatible", "test")
            image = (
                None
                if source == "text"
                else SearchImageInput.model_validate(
                    {
                        source: (
                            "https://example.com/input.png"
                            if source == "url"
                            else "YWJj"
                        ),
                        "region": {"x_min": 0.1, "x_max": 0.9},
                    }
                )
            )
            result = await web.image_search(
                "海报" if source != "base64" else None,
                image=image,
                need_content=True,
            )
            assert result.results[0].image.url == signed_url
            assert result.results[0].image.originurl is None
            assert result.results[0].content[0].type == "text"
            assert result.results[0].content[1].type == "image"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"url": "file:///secret"},
        {"url": "https://user:pass@example.com"},
        {"url": "https://example.com", "base64": "YWJj"},
        {"base64": "data:image/png;base64,YWJj"},
        {"base64": "!invalid"},
        {"base64": ""},
        {"url": "https://"},
        {"url": "https://example.com/a b"},
        {"url": "https://example.com/" + "a" * 8192},
    ],
)
def test_invalid_image_sources(data):
    with pytest.raises(ValidationError):
        SearchImageInput.model_validate(data)


@pytest.mark.parametrize(
    "region",
    [
        {"x_min": 0.9, "x_max": 0.1},
        {"y_min": 1},
        {"x_min": -0.1},
        {"x_max": 1.1},
    ],
)
def test_invalid_regions(region):
    with pytest.raises(ValidationError):
        ImageRegion.model_validate(region)


@pytest.mark.parametrize(
    "operation,args",
    [
        ("text_search", {"query": " "}),
        ("text_search", {"query": "x" * 10001}),
        ("text_search", {"query": "x", "count": 51}),
        ("image_search", {}),
        ("web_fetch", {"url": "file:///secret"}),
    ],
)
def test_invalid_inputs_do_not_send_http(operation, args):
    async def scenario():
        calls = []

        def serve(request):
            calls.append(request)
            return Response(500)

        async with AsyncClient(transport=MockTransport(serve)) as http:
            web = DeepSeekWebClient(http, "https://example.com/v1", "test")
            method = web.fetch if operation == "web_fetch" else getattr(web, operation)
            with pytest.raises(ValidationError):
                await method(**args)
            assert not calls

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 429, 500, 504])
def test_http_errors_are_not_reported_as_empty_results(status):
    async def scenario():
        async with AsyncClient(
            transport=MockTransport(
                lambda _: Response(
                    status,
                    json={"error": {"message": "failed", "code": "test_error"}},
                )
            )
        ) as http:
            web = DeepSeekWebClient(http, "https://example.com/v1", "test")
            with pytest.raises(HTTPStatusError) as error:
                await web.text_search("test")
            assert error.value.response.status_code == status
            with pytest.raises(HTTPStatusError):
                await web.fetch("https://example.com")

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload", [{}, {"error": {"message": "failed"}}, {"type": "text"}]
)
def test_malformed_success_is_not_silently_discarded(payload):
    async def scenario():
        async with AsyncClient(
            transport=MockTransport(lambda _: Response(200, json=payload))
        ) as http:
            web = DeepSeekWebClient(http, "https://example.com/v1", "test")
            with pytest.raises(ValidationError):
                await web.text_search("test")

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "search_enabled,fetch_enabled",
    [(False, False), (True, False), (False, True), (True, True)],
)
def test_optional_tool_visibility_and_legacy_search(search_enabled, fetch_enabled):
    async def scenario():
        service = AsyncMock()

        async def stream(messages, info):
            names = {tool.name for tool in info.function_tools}
            assert ("text_search" in names) == search_enabled
            assert ("image_search" in names) == search_enabled
            assert ("web_fetch" in names) == fetch_enabled
            assert "web_search" in names  # Bocha remains independently available.
            yield "done"

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda r: AgentDependencies(
                r.session_id,
                r.user_id,
                service,
                deepseek_search=service if search_enabled else None,
                fetch=service if fetch_enabled else None,
            ),
            toolsets=[default_toolset],
        )
        # Disabling send does not affect ordinary search and fetch tools.
        await harness.run(
            RunRequest("u1", "1", "test", "test", tool_overrides={"send": False})
        )
        await harness.aclose()

    asyncio.run(scenario())


def test_tools_validate_retry_and_commit_real_http_results():
    async def scenario():
        step = 0
        bodies = []
        calls = [
            ("image_search", {}),
            ("web_fetch", {"url": "https://example.com"}),
            ("text_search", {"query": "资料", "need_content": True}),
            ("image_search", {"query": "海报"}),
        ]

        async def stream(messages, info):
            nonlocal step
            step += 1
            if step == 2:
                assert any(
                    isinstance(p, ToolReturnPart) and p.retry is not None
                    for p in messages[-1].parts
                )
            if step <= len(calls):
                name, args = calls[step - 1]
                yield {0: DeltaToolCall(name, json.dumps(args))}
            else:
                yield "完成"

        def serve(request):
            body = json.loads(request.content)
            bodies.append(body)
            return Response(
                200,
                json=(
                    {"title": "文章", "content": "# 网页正文"}
                    if request.url.path.endswith("fetch")
                    else {"type": body["type"], "results": []}
                ),
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            web = DeepSeekWebClient(http, "https://example.com/v1", "test")
            harness = AgentHarness(
                models={"test": ModelSpec(FunctionModel(stream_function=stream))},
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(
                    r.session_id, r.user_id, deepseek_search=web, fetch=web
                ),
                toolsets=[default_toolset],
            )
            result = await harness.run(RunRequest("u1", "1", "test", "搜索"))
            assert result.output == "完成"
            assert len(bodies) == 3 and result.usage.tool_calls == 3
            assert any(
                isinstance(p, ToolReturnPart)
                and p.tool_name == "web_fetch"
                and isinstance(p.content, FetchResult)
                and p.content.content == "# 网页正文"
                for m in result.messages
                for p in m.parts
            )
            await harness.aclose()
            assert not http.is_closed

    asyncio.run(scenario())


@pytest.mark.parametrize("budget", ["calls", "timeout"])
def test_new_tools_share_budgets_and_do_not_commit_failed_turns(budget):
    async def scenario():
        started = asyncio.Event()
        cancelled = asyncio.Event()

        class SlowFetch:
            async def fetch(self, url: str) -> FetchResult:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
                return FetchResult(title="", content="")

        async def stream(messages, info):
            yield {0: DeltaToolCall("web_fetch", '{"url":"https://example.com"}')}

        harness = AgentHarness(
            models={"test": ModelSpec(FunctionModel(stream_function=stream))},
            store=MemoryConversationStore(),
            deps_type=AgentDependencies,
            dependencies=lambda r: AgentDependencies(
                r.session_id, r.user_id, fetch=SlowFetch()
            ),
            toolsets=[default_toolset],
            tool_timeout_seconds=0.03,
            usage_limits=UsageLimits(tool_calls_limit=0 if budget == "calls" else 10),
        )
        with pytest.raises(UsageLimitExceeded if budget == "calls" else TimeoutError):
            await harness.run(RunRequest("u1", "1", "test", "fetch"))
        assert started.is_set() == (budget == "timeout")
        assert cancelled.is_set() == (budget == "timeout")
        assert not (await harness.store.load("u1")).messages
        await harness.aclose()

    asyncio.run(scenario())
