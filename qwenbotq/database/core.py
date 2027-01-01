# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""MongoDB service with an application-owned document registry."""

from collections.abc import Sequence

from beanie import Document, init_beanie
from motor.motor_asyncio import AsyncIOMotorClient
from nonebot.log import logger

from ..application import runtime
from ..settings import config
from .agents import Agent
from .maintenance import cleanup_obsolete_data
from .recalloffset import RecallOffset
from .recallsess import RecallSessions
from .searchstate import SearchState
from .sessionagent import SessionAgent
from .sessioncontext import SessionContext
from .subscribe import SubscribeStatus
from .user import User
from .vip import Vip

# Register only this application's documents, never another plugin's subclasses.
DOCUMENT_MODELS: tuple[type[Document], ...] = (
    SubscribeStatus,
    User,
    Vip,
    Agent,
    RecallOffset,
    RecallSessions,
    SessionAgent,
    SessionContext,
    SearchState,
)


class Mongo:
    _client: AsyncIOMotorClient | None = None

    @classmethod
    def client(cls) -> AsyncIOMotorClient:
        if cls._client is None:
            cls._client = AsyncIOMotorClient(config.database.uri)
        return cls._client

    @classmethod
    async def register_models(cls, document_models: Sequence[type[Document]]) -> None:
        await init_beanie(
            cls.client()[config.database.name], document_models=document_models
        )


@runtime.on_startup("database")
async def initialize_database() -> None:
    logger.info("正在初始化 QwenBotQ MongoDB 文档...")
    await Mongo.register_models(DOCUMENT_MODELS)
    await cleanup_obsolete_data(
        Mongo.client()[config.database.name],
        context_retention_days=config.ai.context_retention_days if config.ai else 30,
    )


@runtime.on_shutdown("database")
async def close_database() -> None:
    if Mongo._client is not None:
        Mongo._client.close()
        Mongo._client = None
        logger.info("MongoDB 客户端已关闭")
