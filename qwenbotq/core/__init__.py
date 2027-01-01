# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Framework-independent dependency and lifecycle primitives."""

from .lifecycle import Component, ComponentState, Lifecycle, Phase, current_component
from .help import HelpRegistry

__all__ = [
    "Component",
    "ComponentState",
    "Lifecycle",
    "Phase",
    "current_component",
    "HelpRegistry",
]
