# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Request, result and event types, independent of NoneBot."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic_ai.messages import ModelMessage, UserContent
from pydantic_ai.models import Model
from pydantic_ai.native_tools import AbstractNativeTool
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage

from ..services.contracts import InvocationContext
from .context import HarnessContext


@dataclass(frozen=True)
class ModelSpec:
    model: Model
    context_length: int | None = None
    max_tokens: int | None = None
    support_images: bool = False
    native_tools: tuple[AbstractNativeTool, ...] = ()


@dataclass(frozen=True)
class RunRequest:
    session_id: str
    user_id: str
    model: str
    prompt: str | Sequence[UserContent]
    instructions: str = "你是我的人工智能助手，请根据我的要求提供帮助。"
    model_settings: ModelSettings = field(default_factory=lambda: ModelSettings())
    unsafe: bool = False
    context: InvocationContext | None = None
    use_send_tool: bool = True
    register_tools: bool = True
    tool_overrides: Mapping[str, bool] = field(default_factory=dict)

    def tool_enabled(self, name: str) -> bool:
        return (
            self.register_tools
            and self.tool_overrides.get(name, True)
            and (name != "send" or self.use_send_tool)
        )

    @property
    def send_tool_enabled(self) -> bool:
        return self.tool_enabled("send")

    @property
    def harness_context(self) -> HarnessContext:
        """Expose this request's trusted scope to dependency factories."""
        return HarnessContext(self.session_id, self.user_id, self.context)


@dataclass(frozen=True)
class RunResult:
    output: str
    messages: tuple[ModelMessage, ...]
    usage: RunUsage
    context_tokens: int
    summarized: bool = False
    aborted: bool = False


EventKind = Literal[
    "model_request",
    "model_response",
    "text_delta",
    "reasoning_delta",
    "tool_call",
    "native_tool_call",
    "tool_result",
    "answer",
    "context_compacted",
    "compaction_failed",
    "completed",
    "aborted",
]


@dataclass(frozen=True)
class HarnessEvent:
    kind: EventKind
    session_id: str
    step: int = 0
    text: str = ""
    tool_name: str | None = None
    tool_call_id: str | None = None


EventHandler = Callable[[HarnessEvent], Awaitable[None]]


class AgentRequestError(ValueError):
    """The request violates the selected model or session policy."""


class MissingResponseError(RuntimeError):
    """The model finished without sending or aborting after one reminder."""

    def __init__(self) -> None:
        super().__init__("模型未能正常回应，请联系开发者")
