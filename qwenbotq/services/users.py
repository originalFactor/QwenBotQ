# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""User operations shared by fixed commands and harness tools."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from random import randint
from weakref import WeakValueDictionary
import asyncio

from beanie import SortDirection
from nonebot.adapters.onebot.v11 import Bot

from ..bot_utils import get_nick, get_user
from ..database import User
from .contracts import (
    FeatureError,
    RankEntry,
    Ranking,
    SignResult,
    TransferResult,
    UserInfo,
)

_user_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def user_lock(user_id: str) -> asyncio.Lock:
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[user_id] = lock
    return lock


@dataclass(frozen=True)
class UserService:
    session_id: str
    user_id: str
    bot: Bot
    sign_min: int
    sign_max: int
    load_user: Callable[[str], Awaitable[User]] = get_user

    async def info(self, user_id: str | None = None) -> UserInfo:
        user = await self.load_user(user_id or self.user_id)
        return UserInfo(
            user_id=user.id,
            nickname=await get_nick(self.session_id, user.id, self.bot),
            coins=user.coins,
            signed_in=user.sign_expire > date.today(),
            sign_expire=user.sign_expire,
            model=user.model,
            partner_id=(
                user.binded.id
                if user.binded and user.binded.expire > date.today()
                else None
            ),
        )

    async def sign_in(self) -> SignResult:
        async with user_lock(self.user_id):
            user = await self.load_user(self.user_id)
            if user.sign_expire > date.today():
                return SignResult(
                    already_signed=True,
                    awarded_coins=0,
                    balance=user.coins,
                    expire=user.sign_expire,
                )
            coins = randint(self.sign_min, self.sign_max)
            expire = date.today() + timedelta(days=1)
            await user.set({"sign_expire": expire})
            await user.inc({"coins": coins})
            return SignResult(
                already_signed=False,
                awarded_coins=coins,
                balance=user.coins,
                expire=expire,
            )

    async def transfer(self, target_id: str, amount: int) -> TransferResult:
        if amount < 0:
            raise FeatureError("不允许反向转账积分。")
        if target_id == self.user_id:
            raise FeatureError("不允许给自己转账。")
        async with user_lock(self.user_id):
            user = await self.load_user(self.user_id)
            if user.coins < amount:
                raise FeatureError(f"积分余额不足以转账 {amount} 积分。")
            target = await self.load_user(target_id)
            await target.inc({"coins": amount})
            await user.inc({"coins": -amount})
            return TransferResult(
                target_id=target_id,
                target_nickname=await get_nick(self.session_id, target_id, self.bot),
                amount=amount,
                balance=user.coins,
            )

    async def ranking(self) -> Ranking:
        caller = await self.load_user(self.user_id)
        members: list[dict] | None = None
        if self.session_id.startswith("g"):
            try:
                members = await self.bot.get_group_member_list(
                    group_id=int(self.session_id[1:])
                )
            except Exception:
                pass
        member_ids = (
            [str(member["user_id"]) for member in members]
            if members is not None
            else None
        )
        scope = {"_id": {"$in": member_ids}} if member_ids is not None else {}
        top = await User.find(
            scope, sort=[("coins", SortDirection.DESCENDING)], limit=10
        ).to_list()
        caller_rank = (
            1 + await User.find({**scope, "coins": {"$gt": caller.coins}}).count()
        )
        if caller.id not in [user.id for user in top]:
            top = [*top[:9], caller]
        nicknames = {
            str(m["user_id"]): m.get("card") or m.get("nickname") or str(m["user_id"])
            for m in members or []
        }
        entries = []
        for rank, user in enumerate(top, 1):
            nickname = nicknames.get(user.id) or await get_nick(
                self.session_id, user.id, self.bot
            )
            entries.append(
                RankEntry(
                    rank=caller_rank if user.id == caller.id else rank,
                    user_id=user.id,
                    nickname=nickname,
                    coins=user.coins,
                )
            )
        return Ranking(
            scope="group" if members is not None else "global",
            entries=entries,
            caller_rank=caller_rank,
        )
