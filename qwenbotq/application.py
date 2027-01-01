# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Application state; feature modules register lifecycle hooks here."""

from nonebot.log import logger

from .core import HelpRegistry, Lifecycle
from .features import get_components
from .settings import config


def _report_failure(name: str, error: Exception) -> None:
    logger.opt(exception=error).error(f"QwenBotQ 组件 {name} 失败")


runtime = Lifecycle(get_components(config), reporter=_report_failure)
help_registry = HelpRegistry(runtime.is_ready)


class Help:
    """Feature-facing facade, independent of the help image renderer/plugin."""

    @classmethod
    def get_help(cls, with_superuser: bool = False) -> str:
        return help_registry.render(with_superuser)

    @classmethod
    def append_help(cls, msg: str) -> None:
        help_registry.append(msg)

    @classmethod
    def append_superuser_help(cls, msg: str) -> None:
        help_registry.append(msg, superuser=True)
