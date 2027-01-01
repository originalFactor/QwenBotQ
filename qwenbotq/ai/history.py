# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Conversation storage contracts and versioned message serialization."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
import json
from typing import Any, Literal, Protocol

from pydantic_ai.messages import (
    ImageUrl,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserContent,
    UserPromptPart,
)

MessageFormat = Literal["openai", "pydantic-ai"]


@dataclass
class Conversation:
    messages: list[ModelMessage] = field(default_factory=list)
    total_tokens: int = 0


class ConversationStore(Protocol):
    async def load(self, session_id: str) -> Conversation: ...
    async def save(self, session_id: str, conversation: Conversation) -> None: ...
    async def clear(self, session_id: str) -> None: ...


class MemoryConversationStore:
    """Useful for embedding and tests; callers never share mutable history."""

    def __init__(self) -> None:
        self._conversations: dict[str, Conversation] = {}

    async def load(self, session_id: str) -> Conversation:
        return deepcopy(self._conversations.get(session_id, Conversation()))

    async def save(self, session_id: str, conversation: Conversation) -> None:
        self._conversations[session_id] = deepcopy(conversation)

    async def clear(self, session_id: str) -> None:
        self._conversations.pop(session_id, None)


def without_instructions(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """Persist dialogue, not a previous turn's system instructions."""
    result: list[ModelMessage] = []
    for message in deepcopy(messages):
        if isinstance(message, ModelRequest):
            parts = [p for p in message.parts if not isinstance(p, SystemPromptPart)]
            if parts:
                result.append(replace(message, parts=parts, instructions=None))
        else:
            result.append(message)
    return result


def encode_history(messages: Sequence[ModelMessage]) -> list[dict[str, Any]]:
    return ModelMessagesTypeAdapter.dump_python(
        without_instructions(messages), mode="json"
    )


def decode_history(
    data: list[dict[str, Any]], message_format: MessageFormat = "openai"
) -> list[ModelMessage]:
    if message_format == "pydantic-ai":
        return without_instructions(ModelMessagesTypeAdapter.validate_python(data))
    if message_format != "openai":
        raise ValueError(f"Unsupported conversation format: {message_format}")
    return _decode_legacy(data)


def _legacy_content(content: Any) -> str | list[UserContent]:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise ValueError("Legacy user content must be text or a content array")
    result: list[UserContent] = []
    for part in content:
        match part:
            case {"type": "text", "text": str(text)}:
                result.append(text)
            case {"type": "image_url", "image_url": {"url": str(url)}}:
                result.append(ImageUrl(url))
            case _:
                raise ValueError("Unsupported legacy content part")
    return result


def _decode_legacy(data: list[dict[str, Any]]) -> list[ModelMessage]:
    result: list[ModelMessage] = []
    tool_names: dict[str, str] = {}
    for message in data:
        role = message.get("role")
        if role == "system":
            continue
        if role == "user":
            request = ModelRequest(
                [UserPromptPart(_legacy_content(message["content"]))]
            )
        elif role == "tool":
            call_id = message["tool_call_id"]
            name = message.get("name") or tool_names.get(call_id)
            if not name:
                raise ValueError("Legacy tool result has no matching tool name")
            request = ModelRequest(
                [ToolReturnPart(name, message.get("content", ""), tool_call_id=call_id)]
            )
        elif role == "assistant":
            parts: list[TextPart | ToolCallPart] = []
            if content := message.get("content"):
                parts.append(TextPart(content))
            for call in message.get("tool_calls") or []:
                function = call["function"]
                tool_names[call["id"]] = function["name"]
                parts.append(
                    ToolCallPart(
                        function["name"], function["arguments"], tool_call_id=call["id"]
                    )
                )
            if parts:
                result.append(ModelResponse(parts))
            continue
        else:
            raise ValueError(f"Unsupported legacy message role: {role}")
        if result and isinstance(result[-1], ModelRequest):
            previous = result[-1]
            result[-1] = replace(previous, parts=[*previous.parts, *request.parts])
        else:
            result.append(request)
    return result


def prompt_text(prompt: str | Sequence[UserContent]) -> str:
    if isinstance(prompt, str):
        return prompt
    return "\n".join(
        (
            item
            if isinstance(item, str)
            else (
                f"[图片:{item.url}]"
                if isinstance(item, ImageUrl)
                else f"[{type(item).__name__}]"
            )
        )
        for item in prompt
    )


def transcript(messages: Sequence[ModelMessage]) -> str:
    lines: list[str] = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, UserPromptPart):
                lines.append("[user] " + prompt_text(part.content))
            elif isinstance(part, TextPart):
                lines.append("[assistant] " + part.content)
            elif isinstance(part, ToolCallPart):
                lines.append(f"[tool call:{part.tool_name}] {part.args_as_json_str()}")
            elif isinstance(part, ToolReturnPart):
                lines.append(
                    f"[tool result:{part.tool_name}] "
                    + json.dumps(part.content, ensure_ascii=False, default=str)
                )
    return "\n\n".join(lines)


def estimate_tokens(messages: Sequence[ModelMessage]) -> int:
    """Conservative character estimate, used only when provider usage is missing."""
    return len(transcript(messages)) + 4 * len(messages)
