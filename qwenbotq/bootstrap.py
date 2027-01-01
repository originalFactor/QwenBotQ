# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""The only bridge between NoneBot and the application lifecycle."""

from importlib import import_module

from nonebot import get_driver, load_plugin
from nonebot.exception import IgnoredException
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.message import run_preprocessor

from .application import runtime
from .core import Component, Phase

_plugin_components: dict[str, str] = {}


def _load_component(component: Component) -> bool:
    if not component.plugin:
        import_module(component.module)
        return True
    if component.module.startswith("qwenbotq."):
        # Also guard matchers created before a feature's import fails.
        _plugin_components[f"qwenbotq:{component.name}"] = component.name
    plugin = load_plugin(component.module)
    if plugin is None:
        return False
    if component.module.startswith("qwenbotq."):
        _plugin_components[plugin.id_] = component.name
    return True


@run_preprocessor
async def require_ready_component(matcher: Matcher) -> None:
    """Guard all handlers, including ones that do not use database DI."""
    name = _plugin_components.get(matcher.plugin_id or "")
    if name is not None and not runtime.is_ready(name):
        raise IgnoredException(f"QwenBotQ component unavailable: {name}")


async def start() -> None:
    await runtime.start()
    unavailable = [
        f"{name} ({state.phase.value})"
        for name, state in runtime.snapshot().items()
        if state.phase in (Phase.FAILED, Phase.BLOCKED)
    ]
    if unavailable:
        logger.warning(f"QwenBotQ 降级运行：{'、'.join(unavailable)}")
    else:
        logger.info("QwenBotQ 所有已启用组件均已就绪")


def setup() -> None:
    get_driver().on_startup(start)
    get_driver().on_shutdown(runtime.stop)
    runtime.load(_load_component)
