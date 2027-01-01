# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Composition root: adapt application settings and own the AI resources."""

from httpx2 import AsyncClient
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from config.ai import AgentLike

from ..application import runtime
from ..database import Agent
from ..models_dev import autofill_models
from ..settings import config
from ..services.assistant import get_agent
from .funcs.web_search import BochaSearchClient
from .dependencies import build_dependencies, release_dependencies
from .feature_tools import business_toolset
from .harness import AgentHarness
from .service import _set_harness
from .skills import load_builtin_skills
from .store import MongoConversationStore
from .tools import AgentDependencies, default_toolset
from .types import ModelSpec

_http_client: AsyncClient | None = None
_harness: AgentHarness[AgentDependencies] | None = None


@runtime.on_startup("ai")
async def start_ai() -> None:
    global _http_client, _harness
    settings = config.ai
    assert settings is not None
    # The runtime invokes stop_ai even if startup fails partway through.
    _http_client = AsyncClient()
    await autofill_models(settings.models_dev, settings.models)
    providers = {
        name: OpenAIProvider(
            base_url=api.base, api_key=api.token, http_client=_http_client
        )
        for name, api in settings.apis.items()
    }
    models = {
        name: ModelSpec(
            OpenAIChatModel(model.model_id, provider=providers[model.api_id]),
            context_length=model.context_length,
            max_tokens=model.max_tokens,
            support_images=model.support_images,
        )
        for name, model in settings.models.items()
    }
    search_config = settings.tools.bocha
    search = (
        BochaSearchClient(_http_client, search_config.endpoint, search_config.token)
        if search_config
        else None
    )
    budgets = settings.harness
    _harness = AgentHarness(
        models=models,
        store=MongoConversationStore(retention_days=settings.context_retention_days),
        deps_type=AgentDependencies,
        dependencies=lambda request: build_dependencies(request, search),
        release_dependencies=release_dependencies,
        toolsets=[default_toolset, business_toolset],
        skills=load_builtin_skills(),
        usage_limits=UsageLimits(
            request_limit=budgets.max_requests,
            tool_calls_limit=budgets.max_tool_calls,
        ),
        timeout_seconds=budgets.timeout_seconds,
        tool_timeout_seconds=budgets.tool_timeout_seconds,
        summarize_threshold=settings.summarize_threshold,
    )
    _set_harness(_harness)


@runtime.on_shutdown("ai")
async def stop_ai() -> None:
    global _http_client, _harness
    _set_harness(None)
    try:
        if _harness is not None:
            await _harness.aclose()
    finally:
        _harness = None
        if _http_client is not None:
            await _http_client.aclose()
            _http_client = None


async def get_sysprompt(name: str) -> Agent | AgentLike | None:
    assert config.ai
    return await get_agent(name, config.ai)


def blocked_by_unsafe(agent: Agent | AgentLike, session_id: str) -> bool:
    return agent.unsafe and not session_id.startswith("u")
