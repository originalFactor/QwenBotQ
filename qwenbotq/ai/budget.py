# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Fit output ceilings to the current request rather than the entire window."""

from dataclasses import dataclass, replace
import json
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, SystemPromptPart
from pydantic_ai.models import ModelRequestContext

from .history import estimate_tokens
from .types import AgentRequestError


@dataclass
class OutputBudget(AbstractCapability[Any]):
    context_length: int | None

    async def prepare_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        window = self.context_length
        if window is None:
            return request_context
        if window < 2:
            raise AgentRequestError("模型上下文上限过小，无法为输入和输出分配空间。")
        parameters = request_context.model_request_parameters
        input_tokens = estimate_tokens(request_context.messages)
        input_tokens += sum(
            len(part.content) for part in parameters.instruction_parts or ()
        )
        input_tokens += sum(
            len(part.content)
            for message in request_context.messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, SystemPromptPart)
        )
        input_tokens += len(
            json.dumps(
                [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters_json_schema,
                    }
                    for tool in (*parameters.function_tools, *parameters.output_tools)
                ],
                ensure_ascii=False,
            )
        )
        # Keep a positive output ceiling strictly below the window. Input fitting
        # and compaction remain separate; this character estimate is not the
        # provider's tokenizer, especially for images and reasoning content.
        remaining = max(1, min(window - 1, window - input_tokens - 32))
        settings = (request_context.model_settings or {}).copy()
        requested = settings.get("max_tokens")
        settings["max_tokens"] = (
            min(requested, remaining) if requested is not None else remaining
        )
        return replace(request_context, model_settings=settings)
