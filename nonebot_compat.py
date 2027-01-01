# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Narrow compatibility fixes for the locked NoneBot lifecycle implementation."""

from importlib.metadata import version
from types import MethodType, TracebackType

from nonebot.internal.driver._lifespan import Lifespan


async def _shutdown(
    self: Lifespan,
    *,
    exc_type: type[BaseException] | None = None,
    exc_val: BaseException | None = None,
    exc_tb: TracebackType | None = None,
) -> None:
    task_group = self.task_group
    try:
        await self._run_lifespan_func(reversed(self._shutdown_funcs))
    finally:
        # A forced exit can cancel an adapter hook. The task group's cancel scope
        # must still exit before the driver's enclosing TaskHandle scope does.
        task_group.cancel_scope.cancel()
        try:
            await task_group.__aexit__(exc_type, exc_val, exc_tb)
        except* Exception:
            # Match NoneBot's handling of background task failures. Exceptions
            # from shutdown hooks and external cancellation still propagate.
            pass
        finally:
            self._task_group = None


def install_shutdown_compat(lifespan: Lifespan) -> None:
    """Fix only NoneBot 2.6.0's stock lifespan, preserving existing hooks."""
    if version("nonebot2") == "2.6.0" and type(lifespan) is Lifespan:
        # Patch this driver instance only; do not change NoneBot's global class
        # or import the main plugin, which must be allowed to fail independently.
        setattr(lifespan, "shutdown", MethodType(_shutdown, lifespan))
