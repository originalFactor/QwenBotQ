# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Validate the real provider adapter with in-memory HTTP transports."""

import asyncio
import json

import pytest
from httpx2 import AsyncClient, MockTransport, Response
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
)
from qwenbotq.ai.funcs.web_search import BochaSearchClient


@pytest.mark.parametrize(
    "context_length,model_max,request_max,expected",
    [
        (None, 500, None, 500),
        (163840, 163840, None, None),
        (163840, 163840, 1024, 1024),
        (163840, 500, 1024, 1024),
        (163840, 500, 163840, None),
        (163840, None, None, None),
    ],
)
def test_openai_compatible_provider_stream_and_settings(
    context_length, model_max, request_max, expected
):
    async def scenario():
        payloads = []

        def serve(request):
            assert request.url.path == "/v1/chat/completions"
            payloads.append(json.loads(request.content))
            chunks = [
                {
                    "id": "test",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "test",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": "你好"},
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "test",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "test",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
                {
                    "id": "test",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "test",
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 20,
                        "completion_tokens": 2,
                        "total_tokens": 22,
                    },
                },
            ]
            content = (
                "".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                + "data: [DONE]\n\n"
            )
            return Response(
                200, headers={"content-type": "text/event-stream"}, content=content
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            provider = OpenAIProvider(
                base_url="https://api.example.com/v1", api_key="test", http_client=http
            )
            harness = AgentHarness(
                models={
                    "test": ModelSpec(
                        OpenAIChatModel("test", provider=provider),
                        context_length=context_length,
                        max_tokens=model_max,
                    )
                },
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
            )
            settings: ModelSettings = {
                "temperature": 0.3,
                "extra_body": {"thinking": {"type": "disabled"}},
            }
            if request_max is not None:
                settings["max_tokens"] = request_max
            result = await harness.run(
                RunRequest(
                    "u1",
                    "1",
                    "test",
                    "你好",
                    instructions="当前指令",
                    model_settings=settings,
                )
            )
            assert result.output == "你好"
            assert result.usage.total_tokens == 22
            assert result.context_tokens == 22
            assert payloads[0]["thinking"] == {"type": "disabled"}
            assert payloads[0]["temperature"] == 0.3
            output_limit = payloads[0].get(
                "max_tokens", payloads[0].get("max_completion_tokens")
            )
            if expected is not None:
                assert output_limit == expected
            if context_length is not None:
                assert 0 < output_limit < context_length
            instructions = next(
                m["content"] for m in payloads[0]["messages"] if m["role"] == "system"
            )
            assert instructions.startswith("交互指引：")
            assert instructions.endswith("\n当前指令")
            assert any(t["function"]["name"] == "abort" for t in payloads[0]["tools"])
            await harness.aclose()
            assert not http.is_closed  # Injected clients remain caller-owned.

    asyncio.run(scenario())


def test_bocha_transport_and_typed_results():
    async def scenario():
        def serve(request):
            assert request.headers["authorization"] == "Bearer test-token"
            body = json.loads(request.content)
            assert (
                body["query"] == "资料"
                and body["count"] == 2
                and body["summary"] is True
            )
            return Response(
                200,
                json={
                    "data": {
                        "webPages": {
                            "value": [
                                {
                                    "name": "标题",
                                    "url": "https://example.com",
                                    "summary": None,
                                }
                            ]
                        },
                        "images": {
                            "value": [
                                {
                                    "contentUrl": "https://example.com/a.jpg",
                                    "hostPageUrl": "https://example.com",
                                }
                            ]
                        },
                    }
                },
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            search = BochaSearchClient(http, "https://example.com/search", "test-token")
            assert "test-token" not in repr(search)
            result = await search.search(
                "资料", freshness="noLimit", include="", exclude="", count=2
            )
            assert result.pages[0].title == "标题"
            assert result.pages[0].summary == ""
            assert result.images[0].contentUrl.endswith("a.jpg")

    asyncio.run(scenario())
