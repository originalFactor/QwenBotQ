# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Explicit dependencies, failure isolation and reverse-order resource cleanup."""

from collections.abc import Awaitable, Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum

Hook = Callable[[], Awaitable[None]]
Reporter = Callable[[str, Exception], None]
current_component: ContextVar[str | None] = ContextVar(
    "qwenbotq_component", default=None
)


class Phase(str, Enum):
    PENDING = "pending"
    DISABLED = "disabled"
    LOADED = "loaded"
    READY = "ready"
    FAILED = "failed"
    BLOCKED = "blocked"
    STOPPED = "stopped"


@dataclass(frozen=True)
class Component:
    name: str
    module: str
    dependencies: tuple[str, ...] = ()
    enabled: bool = True
    plugin: bool = True


@dataclass(frozen=True)
class ComponentState:
    phase: Phase
    reason: str = ""


class Lifecycle:
    """Load once, start in dependency order, and clean up in reverse order."""

    def __init__(
        self, components: Iterable[Component], reporter: Reporter | None = None
    ) -> None:
        specs = list(components)
        self.components = {spec.name: spec for spec in specs}
        if len(self.components) != len(specs):
            raise ValueError("Duplicate component name")
        self.order = self._resolve_order()
        self._states = {
            spec.name: ComponentState(Phase.PENDING if spec.enabled else Phase.DISABLED)
            for spec in specs
        }
        self._startup: dict[str, list[Hook]] = {name: [] for name in self.order}
        self._shutdown: dict[str, list[Hook]] = {name: [] for name in self.order}
        self._reporter = reporter
        self._loaded = False
        self._started = False
        self._stopped = False

    def _resolve_order(self) -> tuple[str, ...]:
        ordered: list[str] = []
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(name: str) -> None:
            if name not in self.components:
                raise ValueError(f"Unknown component dependency: {name}")
            if name in visiting:
                raise ValueError(f"Component dependency cycle: {name}")
            if name in visited:
                return
            visiting.add(name)
            for dependency in self.components[name].dependencies:
                visit(dependency)
            visiting.remove(name)
            visited.add(name)
            ordered.append(name)

        for name in self.components:
            visit(name)
        return tuple(ordered)

    def state(self, name: str) -> ComponentState:
        return self._states[name]

    def is_ready(self, name: str) -> bool:
        return self.state(name).phase is Phase.READY

    def snapshot(self) -> dict[str, ComponentState]:
        return dict(self._states)

    def on_startup(self, name: str) -> Callable[[Hook], Hook]:
        return self._register(self._startup, name)

    def on_shutdown(self, name: str) -> Callable[[Hook], Hook]:
        return self._register(self._shutdown, name)

    def _register(
        self, hooks: dict[str, list[Hook]], name: str
    ) -> Callable[[Hook], Hook]:
        if name not in self.components:
            raise ValueError(f"Unknown component: {name}")

        def register(hook: Hook) -> Hook:
            if self._loaded:
                raise RuntimeError("Lifecycle hooks must be registered during loading")
            hooks[name].append(hook)
            return hook

        return register

    def _blocked_by(self, name: str, expected: Phase) -> tuple[str, ...]:
        return tuple(
            dependency
            for dependency in self.components[name].dependencies
            if self.state(dependency).phase is not expected
        )

    def _block(self, name: str, dependencies: tuple[str, ...]) -> None:
        self._states[name] = ComponentState(
            Phase.BLOCKED, f"Dependencies unavailable: {', '.join(dependencies)}"
        )

    def _fail(self, name: str, error: Exception) -> None:
        self._states[name] = ComponentState(
            Phase.FAILED, f"{type(error).__name__}: {error}"
        )
        if self._reporter:
            self._reporter(name, error)

    def load(self, loader: Callable[[Component], bool]) -> None:
        if self._loaded:
            return
        for name in self.order:
            if self.state(name).phase is Phase.DISABLED:
                continue
            if dependencies := self._blocked_by(name, Phase.LOADED):
                self._block(name, dependencies)
                continue
            token = current_component.set(name)
            try:
                if not loader(self.components[name]):
                    raise RuntimeError("Module loading failed; see import traceback")
            except Exception as error:
                self._fail(name, error)
            else:
                self._states[name] = ComponentState(Phase.LOADED)
            finally:
                current_component.reset(token)
        self._loaded = True

    async def start(self) -> None:
        if not self._loaded:
            raise RuntimeError("Load components before starting")
        if self._stopped:
            raise RuntimeError("A stopped lifecycle cannot be restarted")
        if self._started:
            return
        try:
            for name in self.order:
                if self.state(name).phase is not Phase.LOADED:
                    continue
                if dependencies := self._blocked_by(name, Phase.READY):
                    self._block(name, dependencies)
                    continue
                token = current_component.set(name)
                try:
                    for hook in self._startup[name]:
                        await hook()
                except Exception as error:
                    self._fail(name, error)
                    await self._cleanup(name)
                except BaseException:
                    # Cancellation must release partially acquired resources too.
                    await self._cleanup(name)
                    raise
                else:
                    self._states[name] = ComponentState(Phase.READY)
                finally:
                    current_component.reset(token)
        except BaseException:
            await self.stop()
            raise
        self._started = True

    async def _cleanup(self, name: str) -> None:
        for hook in reversed(self._shutdown[name]):
            try:
                await hook()
            except Exception as error:
                if self._reporter:
                    self._reporter(f"{name} (cleanup)", error)

    async def stop(self) -> None:
        if self._stopped:
            return
        for name in reversed(self.order):
            if self.is_ready(name):
                # Stop accepting events before releasing the resources.
                self._states[name] = ComponentState(Phase.STOPPED)
                await self._cleanup(name)
        self._stopped = True
