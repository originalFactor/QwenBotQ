# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Real DeepSeek adapters with offline SSE, native tools and signed history."""

import asyncio
import json

import pytest
from httpx2 import AsyncClient, MockTransport, Response
from pydantic import BaseModel
from pydantic_ai.messages import NativeToolCallPart, NativeToolReturnPart, ThinkingPart
from pydantic_ai.models.deepseek import DeepSeekChatModel, DeepSeekResponsesModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel

from config import loader
from config.ai import LLMConfig
from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    MemoryConversationStore,
    RunRequest,
)
from qwenbotq.ai.history import decode_history, encode_history
from qwenbotq.ai.delivery import ParagraphSender
from qwenbotq.ai.providers import build_models


def settings_for(protocol, *, provider="deepseek", server_tools=()):
    return LLMConfig.model_validate(
        dict(
            apis={
                "test": {
                    "base": "https://gateway.example.com/v1",
                    "token": "test-key",
                    **({"provider": provider} if provider is not None else {}),
                }
            },
            models={
                "test": {
                    "api_id": "test",
                    "model_id": "compatible-alias",
                    "protocol": protocol,
                    "server_tools": list(server_tools),
                }
            },
        )
    )


@pytest.mark.parametrize(
    "provider,protocol,expected",
    [
        ("openai", "chat", OpenAIChatModel),
        ("openai", "responses", OpenAIResponsesModel),
        ("deepseek", "chat", DeepSeekChatModel),
        ("deepseek", "responses", DeepSeekResponsesModel),
    ],
)
def test_provider_protocol_selection(provider, protocol, expected):
    async def scenario():
        async with AsyncClient(
            transport=MockTransport(lambda _: Response(500))
        ) as http:
            spec = build_models(settings_for(protocol, provider=provider), http)["test"]
            assert type(spec.model) is expected
            assert spec.native_tools == ()
            assert not http.is_closed

    asyncio.run(scenario())


@pytest.mark.parametrize("protocol", ["chat", "responses"])
def test_server_tools_select_adapter_per_model_on_shared_gateway(protocol):
    async def scenario():
        settings = settings_for(
            protocol, provider="openai", server_tools=["deepseek_web_search"]
        )
        settings.models["regular"] = settings.models["test"].model_copy(
            update={"model_id": "regular-model", "server_tools": []}
        )
        original = settings.model_dump()
        seen = []

        def serve(request):
            assert request.url.host == "gateway.example.com"
            assert request.url.path == (
                "/v1/responses" if protocol == "responses" else "/v1/chat/completions"
            )
            assert request.headers["authorization"] == "Bearer test-key"
            body = json.loads(request.content)
            seen.append(body["model"])
            assert [
                tool["type"]
                for tool in body.get("tools", [])
                if tool["type"].startswith("deepseek_")
            ] == (
                ["deepseek_web_search"] if body["model"] == "compatible-alias" else []
            )
            return (responses_sse if protocol == "responses" else chat_sse)("完成")

        async with AsyncClient(transport=MockTransport(serve)) as http:
            specs = build_models(settings, http)
            assert type(specs["test"].model) is (
                DeepSeekResponsesModel if protocol == "responses" else DeepSeekChatModel
            )
            assert type(specs["regular"].model) is (
                OpenAIResponsesModel if protocol == "responses" else OpenAIChatModel
            )
            harness = AgentHarness(
                models=specs,
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
            )
            for model in ("test", "regular"):
                result = await harness.run(RunRequest(model, "1", model, "查询"))
                assert result.output == "完成"
            assert seen == ["compatible-alias", "regular-model"]
            assert settings.model_dump() == original
            await harness.aclose()
            assert not http.is_closed

    asyncio.run(scenario())


@pytest.mark.parametrize("provider", [None, "openai"])
def test_server_tools_survive_legacy_yaml_backfill(tmp_path, monkeypatch, provider):
    class Settings(BaseModel):
        ai: LLMConfig

    path = tmp_path / "config.yml"
    provider_line = "" if provider is None else f"      provider: {provider}\n"
    path.write_text(
        "# Shared gateway\nai:\n  apis:\n    gateway:\n"
        '      base: "https://gateway.example.com/v1"\n      token: "12345" # keep quotes\n'
        + provider_line
        + "  models:\n    deepseek-flash:\n      api_id: gateway\n"
        "      model_id: deepseek-flash\n      protocol: responses\n"
        "      server_tools: [deepseek_web_search, deepseek_read_url]\n"
        "    regular:\n      api_id: gateway\n      model_id: regular-model\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(loader, "CONFIG_PATH", path)
    settings = Settings.model_validate(loader.load_or_generate(Settings))
    assert settings.ai.apis["gateway"].provider == "openai"
    rewritten = path.read_text(encoding="utf-8")
    assert "# Shared gateway" in rewritten
    assert 'token: "12345" # keep quotes' in rewritten
    assert "provider: openai" in rewritten

    async def scenario():
        async with AsyncClient(
            transport=MockTransport(lambda _: Response(500))
        ) as http:
            specs = build_models(settings.ai, http)
            assert type(specs["deepseek-flash"].model) is DeepSeekResponsesModel
            assert len(specs["deepseek-flash"].native_tools) == 2
            assert type(specs["regular"].model) is OpenAIChatModel
            assert specs["regular"].native_tools == ()

    asyncio.run(scenario())
    assert Settings.model_validate(loader.load_or_generate(Settings)) == settings
    assert path.read_text(encoding="utf-8") == rewritten


@pytest.mark.parametrize("thinking", [False, True])
def test_responses_thinking_settings_and_summary_without_server_tools(thinking):
    async def scenario():
        payloads = []

        def serve(request):
            body = json.loads(request.content)
            payloads.append(body)
            if body.get("stream"):
                assert (body["reasoning"]["effort"] != "none") == thinking
                assert "thinking" not in body
                assert any(
                    tool["type"] == "deepseek_web_search" for tool in body["tools"]
                )
                return responses_sse("结果")
            assert not body.get("tools")
            return Response(
                200,
                json={
                    "id": "summary_1",
                    "object": "response",
                    "created_at": 1,
                    "model": "compatible-alias",
                    "status": "completed",
                    "store": False,
                    "output": [
                        {
                            "id": "summary_msg",
                            "type": "message",
                            "status": "completed",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "摘要",
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 2,
                        "total_tokens": 12,
                    },
                },
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            models = build_models(
                settings_for("responses", server_tools=["deepseek_web_search"]), http
            )
            harness = AgentHarness(
                models=models,
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
                summarize_threshold=0.001,
            )
            result = await harness.run(
                RunRequest(
                    "u1",
                    "1",
                    "test",
                    "查询",
                    model_settings={"thinking": thinking},
                )
            )
            assert result.output == "结果" and result.summarized
            assert len(payloads) == 2
            await harness.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kind,action,status",
    [
        ("search", {"type": "search", "queries": ["资料"]}, "completed"),
        (
            "deep_search",
            {"type": "open_page", "url": "https://example.com"},
            "completed",
        ),
        (
            "deep_search",
            {"type": "find_in_page", "url": "https://example.com", "pattern": "资料"},
            "completed",
        ),
        ("image_search", {"type": "search", "queries": []}, "completed"),
        ("deep_image_search", {"type": "search", "queries": []}, "completed"),
        ("search", {"type": "search", "queries": ["资料"]}, "failed"),
    ],
)
def test_responses_native_search_variants_replay(kind, action, status):
    async def scenario():
        item = {
            "type": "web_search_call",
            "id": "srv_search_1",
            "kind": kind,
            "action": action,
            "status": status,
        }
        if status == "failed":
            item["error"] = {"code": "unavailable"}
        payloads = []

        def serve(request):
            body = json.loads(request.content)
            payloads.append(body)
            if len(payloads) == 2:
                assert (
                    next(i for i in body["input"] if i.get("type") == "web_search_call")
                    == item
                )
            return responses_sse("完成", item if len(payloads) == 1 else None)

        async with AsyncClient(transport=MockTransport(serve)) as http:
            harness = AgentHarness(
                models=build_models(
                    settings_for("responses", server_tools=["deepseek_web_search"]),
                    http,
                ),
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
            )
            await harness.run(RunRequest("u1", "1", "test", "搜索"))
            await harness.run(RunRequest("u1", "1", "test", "继续"))
            assert len(payloads) == 2
            await harness.aclose()

    asyncio.run(scenario())


def responses_sse(text, web_item=None, *, reasoning_items=()):
    message = {
        "id": "msg_1",
        "type": "message",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    output = list(reasoning_items) + ([web_item] if web_item else []) + [message]
    response = {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "model": "compatible-alias",
        "status": "completed",
        "store": False,
        "output": output,
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 10,
            "output_tokens": 2,
            "total_tokens": 12,
            "server_tool_use": {
                "tool_search": 0,
                "tool_fetch": 1,
                "tool_image_search": 0,
            },
        },
    }
    events = [
        {
            "type": "response.created",
            "response": {
                **response,
                "status": "in_progress",
                "output": [],
                "usage": None,
            },
        }
    ]
    for index, item in enumerate(reasoning_items):
        events.append(
            {
                "type": "response.output_item.added",
                "output_index": index,
                "item": {
                    **item,
                    "summary": [],
                    "content": [],
                    "encrypted_content": None,
                },
            }
        )
        for content_index, content in enumerate(item.get("content", [])):
            text_value = content["text"]
            for delta in (text_value[:2], text_value[2:]):
                events.append(
                    {
                        "type": "response.reasoning_text.delta",
                        "output_index": index,
                        "item_id": item["id"],
                        "content_index": content_index,
                        "delta": delta,
                    }
                )
        for summary_index, summary in enumerate(item["summary"]):
            events.append(
                {
                    "type": "response.reasoning_summary_part.added",
                    "output_index": index,
                    "item_id": item["id"],
                    "summary_index": summary_index,
                    "part": {"type": "summary_text", "text": ""},
                }
            )
            text_value = summary["text"]
            for delta in (text_value[:2], text_value[2:]):
                events.append(
                    {
                        "type": "response.reasoning_summary_text.delta",
                        "output_index": index,
                        "item_id": item["id"],
                        "summary_index": summary_index,
                        "delta": delta,
                    }
                )
        events.append(
            {
                "type": "response.output_item.done",
                "output_index": index,
                "item": item,
            }
        )
    if web_item:
        events.extend(
            [
                {
                    "type": "response.output_item.added",
                    "output_index": len(reasoning_items),
                    "item": {**web_item, "status": "in_progress"},
                },
                {
                    "type": "response.output_item.done",
                    "output_index": len(reasoning_items),
                    "item": web_item,
                },
            ]
        )
    index = len(reasoning_items) + (1 if web_item else 0)
    events.extend(
        [
            {
                "type": "response.output_item.added",
                "output_index": index,
                "item": {**message, "status": "in_progress", "content": []},
            },
            {
                "type": "response.content_part.added",
                "output_index": index,
                "item_id": "msg_1",
                "content_index": 0,
                "part": {"type": "output_text", "text": "", "annotations": []},
            },
            {
                "type": "response.output_text.delta",
                "output_index": index,
                "item_id": "msg_1",
                "content_index": 0,
                "delta": text,
            },
            {
                "type": "response.output_text.done",
                "output_index": index,
                "item_id": "msg_1",
                "content_index": 0,
                "text": text,
            },
            {
                "type": "response.content_part.done",
                "output_index": index,
                "item_id": "msg_1",
                "content_index": 0,
                "part": message["content"][0],
            },
            {
                "type": "response.output_item.done",
                "output_index": index,
                "item": message,
            },
            {"type": "response.completed", "response": response},
        ]
    )
    return Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(
            "data: " + json.dumps({**event, "sequence_number": i}) + "\n\n"
            for i, event in enumerate(events)
        ),
    )


@pytest.mark.parametrize("provider", ["openai", "deepseek"])
@pytest.mark.parametrize("mode", ["raw", "summary", "both", "encrypted_only", "mixed"])
def test_responses_reasoning_events_include_raw_content_without_duplicates(
    provider, mode
):
    async def scenario():
        item = {
            "id": "reasoning_1",
            "type": "reasoning",
            "summary": (
                [{"type": "summary_text", "text": "公开思考摘要"}]
                if mode in ("summary", "both")
                else []
            ),
            "encrypted_content": "opaque-encrypted-thinking",
        }
        if mode in ("raw", "both", "mixed"):
            item["content"] = [
                {"type": "reasoning_text", "text": "第一段思考内容"},
                {"type": "reasoning_text", "text": "第二段思考内容"},
            ]
        items = [item]
        if mode == "mixed":
            items.append(
                {
                    "id": "reasoning_2",
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": "公开思考摘要"}],
                }
            )
            items.append(
                {
                    "id": "reasoning_3",
                    "type": "reasoning",
                    "summary": [],
                    "content": [{"type": "reasoning_text", "text": "尾部思考内容"}],
                }
            )
        events, sent = [], []

        async def send(text):
            sent.append(text)

        paragraphs = ParagraphSender(send)

        async def collect(event):
            events.append(event)
            await paragraphs(event)

        async with AsyncClient(
            transport=MockTransport(
                lambda _: responses_sse("结果", reasoning_items=items)
            )
        ) as http:
            harness = AgentHarness(
                models=build_models(settings_for("responses", provider=provider), http),
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
            )
            result = await harness.run(
                RunRequest("u1", "1", "test", "查询", use_send_tool=False),
                on_event=collect,
            )
            assert result.output == "结果"
            reasoning = [e for e in events if e.kind == "reasoning_delta"]
            expected = {
                "raw": "第一段思考内容\n\n第二段思考内容",
                "summary": "公开思考摘要",
                "both": "公开思考摘要",
                "encrypted_only": "",
                "mixed": "第一段思考内容\n\n第二段思考内容公开思考摘要尾部思考内容",
            }[mode]
            assert "".join(e.text for e in reasoning) == expected
            assert all(e.session_id == "u1" and e.step == 1 for e in reasoning)
            assert sent == ["结果"]
            assert all("opaque-encrypted-thinking" not in e.text for e in events)
            parts = [
                p
                for m in result.messages
                for p in m.parts
                if isinstance(p, ThinkingPart)
            ]
            assert len(parts) == len(items)
            assert parts[0].signature == item["encrypted_content"]
            if "content" in item:
                assert parts[0].provider_details is not None
                assert parts[0].provider_details["raw_content"] == [
                    c["text"] for c in item["content"]
                ]
            # Native persistence must keep the raw text and signatures intact,
            # while a second turn emits only its own newly generated reasoning.
            stored = await harness.store.load("u1")
            stored.messages = decode_history(
                encode_history(stored.messages), "pydantic-ai"
            )
            await harness.store.save("u1", stored)
            events.clear()
            await harness.run(
                RunRequest("u1", "1", "test", "继续", use_send_tool=False),
                on_event=collect,
            )
            assert (
                "".join(e.text for e in events if e.kind == "reasoning_delta")
                == expected
            )
            assert sent == ["结果", "结果"]
            await harness.aclose()

    asyncio.run(scenario())


def chat_sse(text, web_item=None):
    chunks = [{"delta": {"role": "assistant", "content": text}, "finish_reason": None}]
    final = {}
    if web_item:
        final["server_tool_calls"] = [
            {
                "index": 0,
                "calls": [
                    {
                        "index": 0,
                        "id": web_item["id"],
                        "type": "deepseek_read_url",
                        "kind": web_item["kind"],
                        "status": web_item["status"],
                        "action": {"type": "read_link", "url": web_item["page"]["url"]},
                        "page": web_item["page"],
                        "signature": web_item["signature"],
                    }
                ],
            }
        ]
    chunks.append({"delta": final, "finish_reason": "stop"})
    events = [
        {
            "id": "chat_1",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "compatible-alias",
            "choices": [{"index": 0, **chunk}],
        }
        for chunk in chunks
    ]
    return Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=(
            "".join("data: " + json.dumps(event) + "\n\n" for event in events)
            + "data: [DONE]\n\n"
        ),
    )


@pytest.mark.parametrize("protocol", ["chat", "responses"])
@pytest.mark.parametrize("provider", [None, "openai", "deepseek"])
@pytest.mark.parametrize(
    "server_tools",
    [
        [],
        ["deepseek_read_url"],
        ["deepseek_web_search", "deepseek_read_url"],
    ],
)
def test_server_tools_stream_and_signed_history_replay(
    protocol, provider, server_tools
):
    async def scenario():
        payloads = []
        web_item = {
            "type": "web_search_call",
            "id": "srvtoolu_rl_1",
            "status": "completed",
            "kind": "read_link",
            "action": {"type": "open_page", "url": "https://example.com/article"},
            "page": {
                "url": "https://example.com/article",
                "title": "文章",
                "published_at": None,
            },
            "signature": "opaque-signed-page",
        }

        def serve(request):
            assert request.url.path == (
                "/v1/responses" if protocol == "responses" else "/v1/chat/completions"
            )
            assert request.headers["authorization"] == "Bearer test-key"
            body = json.loads(request.content)
            payloads.append(body)
            assert "previous_response_id" not in body
            assert "web_search_options" not in body
            declarations = body.get("tools", [])
            assert {
                tool["type"]
                for tool in declarations
                if tool["type"].startswith("deepseek_")
            } == set(server_tools)
            assert any(
                tool["type"] == "function"
                and (
                    tool.get("name") == "abort"
                    or tool.get("function", {}).get("name") == "abort"
                )
                for tool in declarations
            )
            signed = web_item if server_tools and len(payloads) == 1 else None
            return (responses_sse if protocol == "responses" else chat_sse)(
                "已阅读", signed
            )

        async with AsyncClient(transport=MockTransport(serve)) as http:
            specs = build_models(
                settings_for(protocol, provider=provider, server_tools=server_tools),
                http,
            )
            harness = AgentHarness(
                models=specs,
                store=MemoryConversationStore(),
                deps_type=AgentDependencies,
                dependencies=lambda r: AgentDependencies(r.session_id, r.user_id),
            )
            events = []

            async def collect(event):
                events.append(event)

            first = await harness.run(
                RunRequest("u1", "1", "test", "阅读 https://example.com/article"),
                on_event=collect,
            )
            assert first.output == "已阅读"
            calls = [e for e in events if e.kind == "native_tool_call"]
            assert len(calls) == (1 if server_tools else 0)
            if calls:
                assert calls[0].tool_call_id == web_item["id"]
                assert calls[0].step == 1
                assert "https://example.com/article" in calls[0].text
                assert "opaque-signed-page" not in calls[0].text
            # Include the actual native persistence codec before following up.
            stored = await harness.store.load("u1")
            stored.messages = decode_history(
                encode_history(stored.messages), "pydantic-ai"
            )
            await harness.store.save("u1", stored)
            await harness.run(RunRequest("u1", "1", "test", "继续"))
            assert len(payloads) == 2
            if server_tools:
                parts = [
                    p
                    for m in stored.messages
                    for p in m.parts
                    if isinstance(p, (NativeToolCallPart, NativeToolReturnPart))
                ]
                assert (
                    next(
                        p.provider_details["deepseek_web_tool"]["signature"]
                        for p in parts
                        if p.provider_details
                        and "deepseek_web_tool" in p.provider_details
                    )
                    == web_item["signature"]
                )
                if protocol == "responses":
                    replay = next(
                        i
                        for i in payloads[1]["input"]
                        if i.get("type") == "web_search_call"
                    )
                    assert replay == web_item
                    assert first.usage.details["tool_fetch"] == 1
                else:
                    replay = next(
                        m for m in payloads[1]["messages"] if m.get("server_tool_calls")
                    )
                    call = replay["server_tool_calls"][0]["calls"][0]
                    assert call["signature"] == web_item["signature"]
                    assert call["kind"] == "read_link"
            await harness.aclose()
            assert not http.is_closed

    asyncio.run(scenario())
