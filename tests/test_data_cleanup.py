# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Targeted archive retirement and automatic model-context expiration."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from qwenbotq.ai.store import MongoConversationStore
from qwenbotq.database.maintenance import cleanup_obsolete_data
from qwenbotq.database.sessioncontext import SessionContext, save_session_context


def test_migration_only_drops_retired_archive_and_preserves_legacy_context_for_grace_period():
    async def scenario():
        contexts = SimpleNamespace(delete_many=AsyncMock(), update_many=AsyncMock())
        database = Mock()
        database.drop_collection = AsyncMock()
        database.__getitem__ = Mock(return_value=contexts)
        before = datetime.now(timezone.utc)
        await cleanup_obsolete_data(database, context_retention_days=7)
        database.drop_collection.assert_awaited_once_with("SessionMessage")
        database.__getitem__.assert_called_once_with("SessionContext")
        contexts.delete_many.assert_any_await({"messages": {"$size": 0}})
        selector, update = contexts.update_many.call_args.args
        assert selector == {"expires_at": None}
        assert update["$set"]["expires_at"] >= before + timedelta(days=7)

    asyncio.run(scenario())


def test_successful_save_renews_retention_and_expired_load_is_empty_before_ttl_sweep():
    async def scenario():
        record = SimpleNamespace(
            messages=[],
            message_format="pydantic-ai",
            total_tokens=0,
            expires_at=None,
            save=AsyncMock(),
            delete=AsyncMock(),
        )
        store = MongoConversationStore(retention_days=7)
        with patch.object(SessionContext, "get", AsyncMock(return_value=record)):
            before = datetime.now(timezone.utc)
            await save_session_context("u7", [], 0, retention_days=7)
            assert record.expires_at >= before + timedelta(days=7)
            record.expires_at = (before - timedelta(seconds=1)).replace(tzinfo=None)
            assert not (await store.load("u7")).messages
            record.delete.assert_awaited_once()
        index = SessionContext.Settings.indexes[0].document
        assert index["expireAfterSeconds"] == 0

    asyncio.run(scenario())
