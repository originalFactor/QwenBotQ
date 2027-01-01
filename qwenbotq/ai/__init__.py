# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Internal agent composition API, passive outside NoneBot plugin loading."""

from .context import HarnessContext
from .harness import AgentHarness, BoundAgentHarness
from .feature_tools import business_toolset
from ..services.contracts import InvocationContext, MessageDeliveryError
from .history import Conversation, ConversationStore, MemoryConversationStore
from .service import get_harness
from .skills import Skill, load_builtin_skills
from .tools import AgentDependencies, SearchClient, WebSearchResult, default_toolset
from .web import (
    DeepSeekSearchClient,
    DeepSeekWebClient,
    FetchClient,
    FetchResult,
    ImageRegion,
    ImageSearchResult,
    SearchImageInput,
    TextSearchResult,
)
from .types import (
    AgentRequestError,
    EventHandler,
    HarnessEvent,
    ModelSpec,
    MissingResponseError,
    PromptInjection,
    RunRequest,
    RunResult,
)

__all__ = [
    "AgentHarness",
    "BoundAgentHarness",
    "HarnessContext",
    "InvocationContext",
    "AgentDependencies",
    "AgentRequestError",
    "Conversation",
    "ConversationStore",
    "MemoryConversationStore",
    "MessageDeliveryError",
    "EventHandler",
    "HarnessEvent",
    "ModelSpec",
    "MissingResponseError",
    "PromptInjection",
    "RunRequest",
    "RunResult",
    "SearchClient",
    "DeepSeekSearchClient",
    "DeepSeekWebClient",
    "FetchClient",
    "FetchResult",
    "ImageRegion",
    "ImageSearchResult",
    "SearchImageInput",
    "TextSearchResult",
    "Skill",
    "WebSearchResult",
    "default_toolset",
    "business_toolset",
    "get_harness",
    "load_builtin_skills",
]

if "__plugin__" in globals():
    from . import plugin as _plugin
