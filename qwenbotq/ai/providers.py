# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Passive model composition; clients and credentials belong to the application."""

from typing import TYPE_CHECKING

from httpx2 import AsyncClient
from pydantic_ai.models.deepseek import DeepSeekChatModel, DeepSeekResponsesModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.native_tools import WebFetchTool, WebSearchTool
from pydantic_ai.providers.deepseek import DeepSeekModelProfile, DeepSeekProvider
from pydantic_ai.providers.openai import OpenAIProvider

from .types import ModelSpec

if TYPE_CHECKING:
    from config.ai import LLMConfig


def build_models(settings: "LLMConfig", http: AsyncClient) -> dict[str, ModelSpec]:
    providers = {
        name: (DeepSeekProvider if api.provider == "deepseek" else OpenAIProvider)(
            base_url=api.base, api_key=api.token, http_client=http
        )
        for name, api in settings.apis.items()
    }
    models = {}
    for name, config in settings.models.items():
        provider = providers[config.api_id]
        native_tools = tuple(
            WebSearchTool() if tool == "deepseek_web_search" else WebFetchTool()
            for tool in dict.fromkeys(config.server_tools)
        )
        if isinstance(provider, DeepSeekProvider):
            model_type = (
                DeepSeekResponsesModel
                if config.protocol == "responses"
                else DeepSeekChatModel
            )
            # Explicit opt-in also supports compatible gateways with model aliases.
            model = model_type(
                config.model_id,
                provider=provider,
                profile=(
                    DeepSeekModelProfile(
                        deepseek_supports_web_tools=True, supports_thinking=True
                    )
                    if native_tools
                    else None
                ),
            )
        else:
            model_type = (
                OpenAIResponsesModel
                if config.protocol == "responses"
                else OpenAIChatModel
            )
            model = model_type(config.model_id, provider=provider)
        models[name] = ModelSpec(
            model,
            context_length=config.context_length,
            max_tokens=config.max_tokens,
            support_images=config.support_images,
            native_tools=native_tools,
        )
    return models
