# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Unsafe access follows private scope or explicit group authorization."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai.models.test import TestModel as OfflineModel

from qwenbotq.ai import (
    AgentDependencies,
    AgentHarness,
    AgentRequestError,
    HarnessContext,
    InvocationContext,
    MemoryConversationStore,
    ModelSpec,
    RunRequest,
)
from qwenbotq.database.sessionagent import (
    SessionAgent,
    get_session_agent,
    get_session_unsafe_allowed,
    set_session_agent,
    set_session_unsafe_allowed,
)


@pytest.mark.parametrize(
    "session_id,invocation,allowed",
    [
        ("u7", None, True),
        ("u7", InvocationContext("100"), True),
        ("g3", None, False),
        ("g3", InvocationContext("100", is_group_admin=True), False),
        ("g3", InvocationContext("100", is_superuser=True), False),
        ("g3", InvocationContext("100", unsafe_allowed=True), True),
        ("invalid", InvocationContext("100", unsafe_allowed=True), False),
    ],
)
@pytest.mark.parametrize("bound", [False, True])
def test_harness_requires_explicit_group_authorization(
    session_id, invocation, allowed, bound
):
    async def scenario():
        store = MemoryConversationStore()
        harness = AgentHarness(
            models={
                "test": ModelSpec(
                    OfflineModel(call_tools=[], custom_output_text="完成")
                )
            },
            store=store,
            deps_type=AgentDependencies,
            dependencies=lambda request: AgentDependencies(
                request.session_id, request.user_id, invocation=request.context
            ),
        )
        context = HarnessContext(session_id, "7", invocation)
        assert context.unsafe_allowed is allowed
        try:
            if bound:
                turn = harness.bind(context).run("问题", model="test", unsafe=True)
            else:
                turn = harness.run(
                    RunRequest(
                        session_id, "7", "test", "问题", unsafe=True, context=invocation
                    )
                )
            if allowed:
                assert (await turn).output == "完成"
                assert (await store.load(session_id)).messages
            else:
                with pytest.raises(AgentRequestError, match="unsafe 使用授权"):
                    await turn
                assert not (await store.load(session_id)).messages
        finally:
            await harness.aclose()

    asyncio.run(scenario())


def test_session_authorization_defaults_and_independent_atomic_updates():
    async def scenario():
        rows = {}

        async def load(session_id):
            row = rows.get(session_id)
            return (
                SessionAgent.model_construct(id=session_id, **row)
                if row is not None
                else None
            )

        async def update(selector, changes, *, upsert):
            assert upsert
            await asyncio.sleep(0)
            rows.setdefault(selector["_id"], {}).update(changes["$set"])

        collection = SimpleNamespace(update_one=AsyncMock(side_effect=update))
        with (
            patch.object(SessionAgent, "get", AsyncMock(side_effect=load)) as get,
            patch.object(SessionAgent, "get_motor_collection", return_value=collection),
        ):
            assert await get_session_unsafe_allowed("u7")
            assert not await get_session_unsafe_allowed("invalid")
            get.assert_not_awaited()
            assert not await get_session_unsafe_allowed("g3")
            rows["g3"] = {"agent": "UNSAFE"}  # Existing record without authorization.
            assert not await get_session_unsafe_allowed("g3")
            await asyncio.gather(
                set_session_unsafe_allowed("g3", True),
                set_session_agent("g3", "custom"),
            )
            assert await get_session_unsafe_allowed("g3")
            assert await get_session_agent("g3") == "custom"
            assert not await get_session_unsafe_allowed("g4")
            await asyncio.gather(
                set_session_unsafe_allowed("g3", False),
                set_session_agent("g3", "UNSAFE"),
            )
            assert not await get_session_unsafe_allowed("g3")
            assert await get_session_agent("g3") == "UNSAFE"
            await set_session_unsafe_allowed("g4", True)
            assert await get_session_agent("g4") == "DEFAULT"
            assert await get_session_unsafe_allowed("g4")
            with pytest.raises(ValueError):
                await set_session_unsafe_allowed("u7", False)

    asyncio.run(scenario())
