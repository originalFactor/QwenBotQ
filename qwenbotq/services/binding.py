# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

from dataclasses import dataclass
from datetime import date
from random import shuffle, randint
import asyncio

from nonebot.adapters.onebot.v11 import Bot

from ..bot_utils import get_nick, get_user
from ..database import apply_bind, get_biggest_coins
from .contracts import FeatureError, PartnerResult

_binding_lock = asyncio.Lock()


@dataclass(frozen=True)
class BindingService:
    session_id: str
    user_id: str
    bot: Bot

    async def bind_partner(self) -> PartnerResult:
        if not self.session_id.startswith("g"):
            raise FeatureError("今日绑定仅限群聊。")
        async with _binding_lock:
            user = await get_user(self.user_id)
            if user.binded and user.binded.expire > date.today():
                partner = await get_user(user.binded.id)
                if not partner.binded or partner.binded.id != user.id:
                    raise FeatureError("绑定数据有误，请联系管理员。")
                expire = user.binded.expire
            else:
                members = list(
                    await self.bot.get_group_member_list(
                        group_id=int(self.session_id[1:])
                    )
                )
                shuffle(members)
                biggest = max(0, await get_biggest_coins())
                for member in members:
                    partner = await get_user(str(member["user_id"]))
                    if (
                        partner.id == user.id
                        or partner.binded
                        and partner.binded.expire > date.today()
                    ):
                        continue
                    if partner.coins > randint(0, biggest):
                        continue
                    expire = await apply_bind(user, partner)
                    break
                else:
                    raise FeatureError("本次没有找到可绑定的群友，请稍后重试。")
            return PartnerResult(
                user_id=partner.id,
                nickname=await get_nick(self.session_id, partner.id, self.bot),
                expire=expire,
            )
