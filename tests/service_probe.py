# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Run service/authority checks after isolated NoneBot initialization."""

import asyncio
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter, Bot
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from qwenbotq.ai import InvocationContext, RunRequest, business_toolset
from qwenbotq.ai import dependencies
from qwenbotq.application import runtime
from qwenbotq.database import User
from qwenbotq.services.admin import AdminService
from qwenbotq.services.contracts import FeatureError
from qwenbotq.services.group import GroupService
from qwenbotq.services.users import UserService
from qwenbotq.services import galleries as gallery_module
from qwenbotq.services import admin as admin_module
from qwenbotq.services import assistant as assistant_module
from qwenbotq.services.assistant import AssistantService
from qwenbotq.services.galleries import GalleryService


async def verify_services():
    class FakeUser:
        def __init__(self, user_id):
            self.id = user_id
            self.coins = 100
            self.sign_expire = date.min

        async def set(self, updates):
            await asyncio.sleep(0)
            for key, value in updates.items():
                setattr(self, key, value)

        async def inc(self, updates):
            await asyncio.sleep(0)
            for key, value in updates.items():
                setattr(self, key, getattr(self, key) + value)

    people = {key: FakeUser(key) for key in ("1", "2")}

    async def load_user(user_id: str) -> User:
        await asyncio.sleep(0)
        return cast(User, people[user_id])

    bot = SimpleNamespace(
        self_id="100",
        get_stranger_info=AsyncMock(return_value={"nickname": "用户"}),
        set_group_ban=AsyncMock(),
        set_group_kick=AsyncMock(),
        delete_msg=AsyncMock(),
        set_group_add_request=AsyncMock(),
        get_group_member_info=AsyncMock(),
        get_msg=AsyncMock(),
    )
    users = UserService("u1", "1", cast(Bot, bot), 5, 5, load_user=load_user)
    other_session = replace(users, session_id="g777")
    results = await asyncio.gather(users.sign_in(), other_session.sign_in())
    assert sum(result.awarded_coins for result in results) == 5
    assert sum(result.already_signed for result in results) == 1
    assert people["1"].coins == 105
    transfers = await asyncio.gather(
        users.transfer("2", 70), other_session.transfer("2", 70), return_exceptions=True
    )
    assert sum(isinstance(result, FeatureError) for result in transfers) == 1
    assert people["1"].coins == 35 and people["2"].coins == 170
    for target, amount in [("1", 1), ("2", -1), ("2", 1000)]:
        with pytest.raises(FeatureError):
            await users.transfer(target, amount)

    async def member_info(**kwargs):
        assert kwargs["group_id"] == 777
        return {"role": "admin" if kwargs["user_id"] == 100 else "member"}

    bot.get_group_member_info.side_effect = member_info
    group = GroupService(777, "1", cast(Bot, bot), reply_id=42)
    with pytest.raises(FeatureError, match="仅本群"):
        await group.mute("2", 60)
    bot.set_group_ban.assert_not_awaited()
    group = replace(group, is_superuser=True)
    await group.mute("2", 60)
    bot.set_group_ban.assert_awaited_once_with(group_id=777, user_id=2, duration=60)
    bot.get_msg.return_value = {
        "group_id": 888,
        "sender": {"user_id": 100},
        "raw_message": "f{a}t{add}",
    }
    with pytest.raises(FeatureError):
        await group.retract()
    bot.delete_msg.assert_not_awaited()
    with pytest.raises(FeatureError):
        await group.review_request(True, "无")
    bot.get_msg.return_value = {
        "group_id": 777,
        "sender": {"user_id": 2},
        "raw_message": "f{a}t{add}",
    }
    with pytest.raises(FeatureError):
        await group.review_request(True, "无")
    bot.set_group_add_request.assert_not_awaited()
    bot.get_msg.return_value = {
        "group_id": 777,
        "sender": {"user_id": 100},
        "raw_message": "f{a}t{add}",
    }
    await group.review_request(True, "无")
    bot.set_group_add_request.assert_awaited_once_with(
        flag="a", sub_type="add", approve=True, reason="无"
    )
    for session_id, superuser in [("g777", True), ("u1", False)]:
        with pytest.raises(FeatureError):
            await AdminService(session_id, superuser, True).renew_vip("u2", 1)
    for session_id in ("g777", "u1"):
        with pytest.raises(FeatureError, match="仅超级用户"):
            await AdminService(session_id, False, True).set_group_unsafe("g777", True)

    set_unsafe = AsyncMock()
    with patch.object(admin_module, "set_session_unsafe_allowed", set_unsafe):
        admin = AdminService("u123", True, False)
        for target in ["u7", "777", "g0", "g-1", "g1junk"]:
            with pytest.raises(FeatureError):
                await admin.set_group_unsafe(target, True)
        set_unsafe.assert_not_awaited()
        await admin.set_group_unsafe("g777", True)
        await admin.set_group_unsafe("g777", False)
        assert [call.args for call in set_unsafe.await_args_list] == [
            ("g777", True),
            ("g777", False),
        ]
        group_admin = AdminService("g777", True, False)
        await group_admin.set_group_unsafe("g777", True)
        await group_admin.set_group_unsafe("g777", False)
        assert set_unsafe.await_count == 4
        with pytest.raises(FeatureError, match="只能授权或撤销本群"):
            await group_admin.set_group_unsafe("g888", True)
        with pytest.raises(FeatureError, match="群聊或私聊"):
            await AdminService("invalid", True, False).set_group_unsafe("g777", True)
        assert set_unsafe.await_count == 4

    settings = dependencies.config.ai
    assert settings is not None
    assistant = AssistantService("g777", "1", settings, True)
    permitted = AsyncMock(return_value=False)
    select = AsyncMock()
    with (
        patch.object(assistant_module, "get_session_unsafe_allowed", permitted),
        patch.object(assistant_module, "set_session_agent", select),
    ):
        with pytest.raises(FeatureError, match="unsafe 使用授权"):
            await assistant.use_agent("UNSAFE")
        select.assert_not_awaited()
        permitted.return_value = True
        await assistant.use_agent("UNSAFE")
        select.assert_awaited_once_with("g777", "UNSAFE")
        with pytest.raises(FeatureError, match="仅本群"):
            await replace(assistant, can_manage_session=False).use_agent("UNSAFE")
        # Custom unsafe agents share the same gate as the built-in name.
        with patch.object(
            assistant_module,
            "get_agent",
            AsyncMock(return_value=SimpleNamespace(unsafe=True)),
        ):
            permitted.return_value = False
            with pytest.raises(FeatureError, match="unsafe 使用授权"):
                await assistant.use_agent("custom")
        permitted.return_value = True
        await replace(assistant, session_id="u1", can_manage_session=False).use_agent(
            "UNSAFE"
        )
        permitted.return_value = False
        await assistant.use_agent("DEFAULT")
        with (
            patch.object(
                assistant_module, "get_vip", AsyncMock(return_value=(True, None))
            ),
            patch.object(
                assistant_module, "get_session_agent", AsyncMock(return_value="UNSAFE")
            ),
        ):
            assert not (await assistant.session_info()).unsafe_allowed

    thumbnail = AsyncMock(return_value=b"image")
    gallery = SimpleNamespace(
        title="结果",
        url="https://example.com/g/1",
        type="Manga",
        rate=4.5,
        published=datetime(2027, 1, 1),
        filecount=12,
        tags=["tag"],
        thumbnail=thumbnail,
    )
    search = AsyncMock(return_value=SimpleNamespace(galleries=[gallery], last=7))
    save_state = AsyncMock()
    with (
        patch.object(
            gallery_module, "EHentaiClient", return_value=SimpleNamespace(search=search)
        ),
        patch.object(gallery_module, "set_search_state", save_state),
        patch.object(
            gallery_module,
            "get_search_state",
            AsyncMock(
                return_value=SimpleNamespace(query="关键词", limit=2, exh=False, next=7)
            ),
        ),
    ):
        service = GalleryService("g777", {})
        page = await service.search("关键词", 2, False)
        assert page.galleries[0].title == "结果" and page.next_cursor == 7
        thumbnail.assert_not_awaited()
        save_state.assert_awaited_with(
            "g777", query="关键词", limit=2, exh=False, next=7
        )
        await service.next_page()
        search.assert_awaited_with(query="关键词", exhentai=False, next=7)
        command_result = await service.search_page("关键词", 2, False, thumbnails=True)
        assert command_result.thumbnails == [b"image"]
        thumbnail.assert_awaited_once()
        with pytest.raises(FeatureError, match="Cookies"):
            await service.search("关键词", 2, True)

    real_bot = Bot(nonebot.get_adapter(Adapter), "100")
    request = RunRequest(
        "g777", "1", "test", "查积分", context=InvocationContext("100")
    )
    with patch.object(dependencies, "get_bot", return_value=real_bot):
        deps = dependencies.build_dependencies(request, None)
        assert deps.context == request.harness_context
        assert deps.context.user_id == "1" and deps.context.group_id == "777"
        assert deps.context.bot_id == "100"
        assert isinstance(deps.users, UserService) and deps.users.user_id == "1"
        assert isinstance(deps.group, GroupService) and deps.group.group_id == 777
        assert deps.admin is None and not deps.can_moderate
        assert deps.binding is not None and deps.galleries is not None
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        names = await business_toolset.get_tools(ctx)
        assert "daily_sign_in" in names and "mute_group_member" not in names
        assert "set_group_unsafe" not in names
        with patch.object(
            runtime,
            "is_ready",
            side_effect=lambda name: name
            not in ("usersystem", "binding", "imagesearch"),
        ):
            disabled = dependencies.build_dependencies(request, None)
            assert (
                disabled.users is None
                and disabled.binding is None
                and disabled.galleries is None
            )
            names = await business_toolset.get_tools(replace(ctx, deps=disabled))
            assert "daily_sign_in" not in names and "search_galleries" not in names
        admin_request = replace(
            request,
            session_id="u123",
            user_id="123",
            context=InvocationContext("100", is_superuser=True),
        )
        privileged = dependencies.build_dependencies(admin_request, None)
        assert privileged.context.group_id is None
        assert privileged.context.user_id == "123" and privileged.context.is_superuser
        assert privileged.group is None and privileged.admin is not None
        names = await business_toolset.get_tools(replace(ctx, deps=privileged))
        assert "renew_ai_vip" in names and "list_recall_listeners" in names
        assert "set_group_unsafe" in names
    # Supplying only identity must not resolve a bot or grant business authority.
    with patch.object(dependencies, "get_bot", side_effect=AssertionError):
        untrusted = dependencies.build_dependencies(
            replace(request, context=None), None
        )
        assert untrusted.context.bot_id is None
        assert not untrusted.context.is_superuser
        assert untrusted.users is None and untrusted.group is None
