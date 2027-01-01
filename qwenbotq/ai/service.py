# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Dependency provider for the bot-owned harness; importing it has no side effects."""

from .harness import AgentHarness
from .tools import AgentDependencies

_active_harness: AgentHarness[AgentDependencies] | None = None


def get_harness() -> AgentHarness[AgentDependencies]:
    """Resolve the running bot's harness, or fail clearly when AI is unavailable."""
    if _active_harness is None:
        raise RuntimeError(
            "AI harness is not running; enable AI and finish bot startup first"
        )
    return _active_harness


def _set_harness(harness: AgentHarness[AgentDependencies] | None) -> None:
    global _active_harness
    _active_harness = harness
