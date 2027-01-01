# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Retire the old raw-message archive and expire unused model history."""

from datetime import datetime, timedelta, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase
from nonebot.log import logger


async def cleanup_obsolete_data(
    database: AsyncIOMotorDatabase,
    *,
    context_retention_days: int,
) -> None:
    # Only the retired QwenBotQ message archive is dropped. Other feature
    # collections, user accounts and OneBot's own history are not migrations.
    await database.drop_collection("SessionMessage")
    contexts = database["SessionContext"]
    now = datetime.now(timezone.utc)
    await contexts.delete_many({"messages": {"$size": 0}})
    await contexts.delete_many({"expires_at": {"$lte": now}})
    # Preserve legacy history: grant one full retention window on migration.
    await contexts.update_many(
        {"expires_at": None},
        {"$set": {"expires_at": now + timedelta(days=context_retention_days)}},
    )
    logger.info("已清理旧消息归档、空上下文及过期上下文")
