# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Bind ready plugin services to the authenticated QQ invocation."""

from dataclasses import dataclass

from nonebot import get_bot
from nonebot.adapters.onebot.v11 import Bot

from ..application import Help, runtime
from ..services.admin import AdminService
from ..services.assistant import AssistantService
from ..services.binding import BindingService
from ..services.galleries import GalleryService
from ..services.group import GroupService
from ..services.users import UserService
from ..services.messages import MessageService
from ..services.onebot_messages import OneBotMessageSource
from ..settings import config
from .tools import AgentDependencies, SearchClient
from .types import RunRequest
from .web import DeepSeekSearchClient, FetchClient


@dataclass(frozen=True)
class HelpService:
    show_admin: bool

    async def help(self) -> str:
        return Help.get_help(self.show_admin)


def build_dependencies(
    request: RunRequest,
    search: SearchClient | None,
    *,
    deepseek_search: DeepSeekSearchClient | None = None,
    fetch: FetchClient | None = None,
) -> AgentDependencies:
    context = request.harness_context
    if context.invocation is None:
        return AgentDependencies(
            context.session_id,
            context.user_id,
            search,
            invocation=request.context,
            deepseek_search=deepseek_search,
            fetch=fetch,
        )
    bot = get_bot(context.invocation.bot_id)
    if not isinstance(bot, Bot):
        raise TypeError("AI feature tools require a OneBot v11 bot")
    group_id = context.group_id
    group = group_id is not None
    can_manage = not group or context.is_superuser or context.is_group_admin
    can_moderate = group and (context.is_superuser or context.is_group_admin)
    group_service = (
        GroupService(
            int(group_id),
            context.user_id,
            bot,
            context.is_superuser,
            context.reply_id,
        )
        if group_id is not None and runtime.is_ready("superuser")
        else None
    )
    # Import feature-specific parsers only when their owner actually loaded.
    galleries = None
    if runtime.is_ready("imagesearch"):
        from ..imagesearch import cookies

        galleries = GalleryService(context.session_id, cookies)
    return AgentDependencies(
        session_id=context.session_id,
        user_id=context.user_id,
        invocation=context.invocation,
        search=search,
        deepseek_search=deepseek_search,
        fetch=fetch,
        users=(
            UserService(
                context.session_id,
                context.user_id,
                bot,
                config.price.daily_sign_min_coins,
                config.price.daily_sign_max_coins,
            )
            if runtime.is_ready("usersystem")
            else None
        ),
        binding=(
            BindingService(context.session_id, context.user_id, bot)
            if group and runtime.is_ready("binding")
            else None
        ),
        galleries=galleries,
        group=group_service,
        assistant=(
            AssistantService(context.session_id, context.user_id, config.ai, can_manage)
            if config.ai
            else None
        ),
        admin=(
            AdminService(
                context.session_id, context.is_superuser, runtime.is_ready("imagecache")
            )
            if context.is_superuser and not group
            else None
        ),
        help=HelpService(context.is_superuser and not group),
        can_moderate=can_moderate,
        can_manage_session=can_manage,
        recalls_available=runtime.is_ready("imagecache"),
        messages=(
            MessageService(
                context.session_id,
                bot,
                OneBotMessageSource(
                    bot,
                    context.session_id,
                    context.message_anchor,
                    context.quoted_message,
                ),
            )
            if context.message_anchor is not None
            else None
        ),
    )


def release_dependencies(dependencies: AgentDependencies) -> None:
    if dependencies.messages is not None:
        dependencies.messages.close()
