# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

import asyncio

import pytest

from qwenbotq.core import Component, HelpRegistry, Lifecycle, Phase, current_component


def component(name, *dependencies, enabled=True):
    return Component(name, name, dependencies, enabled=enabled)


@pytest.mark.parametrize(
    "components, message",
    [
        ([component("a"), component("a")], "Duplicate"),
        ([component("a", "missing")], "Unknown"),
        ([component("a", "b"), component("b", "a")], "cycle"),
        ([component("a", "a")], "cycle"),
    ],
)
def test_invalid_graph_is_rejected_before_loading(components, message):
    with pytest.raises(ValueError, match=message):
        Lifecycle(components)


def test_dependency_order_and_load_failure_are_transitive():
    runtime = Lifecycle(
        [component("feature", "database"), component("database"), component("admin")]
    )
    loaded = []

    def load(spec):
        assert current_component.get() == spec.name
        loaded.append(spec.name)
        return spec.name != "database"

    runtime.load(load)
    runtime.load(load)
    assert loaded == ["database", "admin"]
    assert current_component.get() is None
    assert runtime.state("database").phase is Phase.FAILED
    assert runtime.state("feature").phase is Phase.BLOCKED
    assert "database" in runtime.state("feature").reason
    asyncio.run(runtime.start())
    assert runtime.is_ready("admin")


def test_disabled_component_does_not_import_or_start_dependents():
    runtime = Lifecycle(
        [
            component("optional", enabled=False),
            component("child", "optional"),
            component("grandchild", "child"),
            component("admin"),
        ]
    )
    loaded = []
    runtime.load(lambda spec: loaded.append(spec.name) is None)
    asyncio.run(runtime.start())
    assert loaded == ["admin"]
    assert runtime.state("optional").phase is Phase.DISABLED
    assert runtime.state("child").phase is Phase.BLOCKED
    assert runtime.state("grandchild").phase is Phase.BLOCKED
    assert runtime.is_ready("admin")


def test_partial_startup_is_cleaned_once_and_unrelated_features_survive():
    async def scenario():
        events = []
        runtime = Lifecycle(
            [
                component("database"),
                component("files"),
                component("download", "database", "files"),
                component("admin"),
            ]
        )

        def load(spec):
            async def start():
                events.append("start:" + spec.name)
                if spec.name == "files":
                    raise OSError("port occupied")

            async def stop():
                assert not runtime.is_ready(spec.name)
                events.append("stop:" + spec.name)

            runtime.on_startup(spec.name)(start)
            runtime.on_shutdown(spec.name)(stop)
            return True

        runtime.load(load)
        await runtime.start()
        await runtime.start()
        assert runtime.state("files").phase is Phase.FAILED
        assert runtime.state("download").phase is Phase.BLOCKED
        assert runtime.is_ready("admin")
        await runtime.stop()
        await runtime.stop()
        assert events == [
            "start:database",
            "start:files",
            "stop:files",
            "start:admin",
            "stop:admin",
            "stop:database",
        ]

    asyncio.run(scenario())


def test_shutdown_error_does_not_skip_other_resources():
    async def scenario():
        events = []
        errors = []
        runtime = Lifecycle(
            [component("database"), component("feature", "database")],
            reporter=lambda name, error: errors.append((name, str(error))),
        )

        async def close_database():
            events.append("database")

        async def close_first_resource():
            events.append("first")

        async def close_second_resource():
            events.append("second")
            raise OSError("cleanup failed")

        runtime.on_shutdown("database")(close_database)
        runtime.on_shutdown("feature")(close_first_resource)
        runtime.on_shutdown("feature")(close_second_resource)
        runtime.load(lambda spec: True)
        await runtime.start()
        await runtime.stop()
        assert events == ["second", "first", "database"]
        assert errors == [("feature (cleanup)", "cleanup failed")]

    asyncio.run(scenario())


def test_cancelling_startup_releases_current_and_preceding_resources():
    async def scenario():
        events = []
        runtime = Lifecycle([component("database"), component("feature", "database")])

        async def cancel_startup():
            raise asyncio.CancelledError

        async def close_database():
            events.append("database")

        async def close_feature():
            events.append("feature")

        runtime.on_startup("feature")(cancel_startup)
        runtime.on_shutdown("database")(close_database)
        runtime.on_shutdown("feature")(close_feature)
        runtime.load(lambda spec: True)
        with pytest.raises(asyncio.CancelledError):
            await runtime.start()
        await runtime.stop()
        assert events == ["feature", "database"]
        assert not any(runtime.is_ready(name) for name in runtime.order)
        assert current_component.get() is None

    asyncio.run(scenario())


@pytest.mark.parametrize("failure_phase", ["load", "start"])
def test_help_only_advertises_ready_features_and_keeps_admin_sections_private(
    failure_phase,
):
    async def scenario():
        runtime = Lifecycle([component("broken"), component("healthy")])
        registry = HelpRegistry(runtime.is_ready)

        async def fail():
            raise RuntimeError("startup failure")

        def load(spec):
            registry.append("\n" + spec.name)
            registry.append("\nadmin:" + spec.name, superuser=True)
            if spec.name == "broken":
                if failure_phase == "load":
                    raise ImportError("failure after contributing help")
                runtime.on_startup(spec.name)(fail)
            return True

        runtime.load(load)
        assert "healthy" not in registry.render()
        await runtime.start()
        assert registry.render() == "QwenBotQ 命令列表\nhealthy"
        assert registry.render(True) == "QwenBotQ 命令列表\nhealthy\nadmin:healthy"
        await runtime.stop()
        assert registry.render(True) == "QwenBotQ 命令列表"

    asyncio.run(scenario())
