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
from .tools import AgentDependencies, SearchClient, WebSearchResult, default_toolset
from .types import (
    AgentRequestError,
    EventHandler,
    HarnessEvent,
    ModelSpec,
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
    "RunRequest",
    "RunResult",
    "SearchClient",
    "WebSearchResult",
    "default_toolset",
    "business_toolset",
    "get_harness",
]

if "__plugin__" in globals():
    from . import plugin as _plugin
