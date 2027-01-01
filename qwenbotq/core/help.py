# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Help contributions belong to components and follow their readiness."""

from collections.abc import Callable
from dataclasses import dataclass

from .lifecycle import current_component


@dataclass(frozen=True)
class HelpSection:
    owner: str
    text: str
    superuser: bool


class HelpRegistry:
    def __init__(self, is_ready: Callable[[str], bool]) -> None:
        self._is_ready = is_ready
        self._sections: list[HelpSection] = []

    def append(self, text: str, *, superuser: bool = False) -> None:
        owner = current_component.get()
        if owner is None:
            raise RuntimeError("Register help while loading a component")
        self._sections.append(HelpSection(owner, text, superuser))

    def render(self, with_superuser: bool = False) -> str:
        visible = [s for s in self._sections if self._is_ready(s.owner)]
        regular = "".join(s.text for s in visible if not s.superuser)
        private = (
            "".join(s.text for s in visible if s.superuser) if with_superuser else ""
        )
        return "QwenBotQ 命令列表" + regular + private
