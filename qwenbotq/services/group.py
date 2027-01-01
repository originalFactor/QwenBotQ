# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Group operations enforce caller authority against the current group."""

from dataclasses import dataclass
import re

from nonebot.adapters.onebot.v11 import Bot

from .contracts import FeatureError, MemberInfo


@dataclass(frozen=True)
class GroupService:
    group_id: int
    user_id: str
    bot: Bot
    is_superuser: bool = False
    reply_id: int | None = None

    async def members(self, query: str) -> list[MemberInfo]:
        members = await self.bot.get_group_member_list(group_id=self.group_id)
        matches = []
        for member in members:
            user_id = str(member["user_id"])
            card = member.get("card") or ""
            nickname = member.get("nickname") or ""
            if query.casefold() in f"{user_id} {card} {nickname}".casefold():
                matches.append(
                    MemberInfo(user_id=user_id, nickname=card or nickname or user_id)
                )
                if len(matches) == 20:
                    break
        return matches

    async def authorize(self) -> None:
        if not self.is_superuser:
            member = await self.bot.get_group_member_info(
                group_id=self.group_id, user_id=int(self.user_id), no_cache=True
            )
            if member.get("role") not in ("owner", "admin"):
                raise FeatureError("仅本群群管、群主或超级用户可以执行管理操作。")
        bot_member = await self.bot.get_group_member_info(
            group_id=self.group_id, user_id=int(self.bot.self_id), no_cache=True
        )
        if bot_member.get("role") not in ("owner", "admin"):
            raise FeatureError("机器人需要本群管理员权限。")

    async def mute(self, user_id: str, seconds: int) -> str:
        await self.authorize()
        if not 0 <= seconds <= 2592000:
            raise FeatureError("禁言时间必须为0到2592000秒。")
        await self.bot.set_group_ban(
            group_id=self.group_id, user_id=int(user_id), duration=seconds
        )
        return (
            f"已解除 {user_id} 的禁言。"
            if seconds == 0
            else f"已禁言 {user_id} {seconds} 秒。"
        )

    async def kick(self, user_id: str, reject_rejoin: bool) -> str:
        await self.authorize()
        await self.bot.set_group_kick(
            group_id=self.group_id,
            user_id=int(user_id),
            reject_add_request=reject_rejoin,
        )
        return f"已踢出 {user_id}。"

    async def retract(self) -> str:
        await self.authorize()
        if self.reply_id is None:
            raise FeatureError("请实际引用需要撤回的消息。")
        message = await self.bot.get_msg(message_id=self.reply_id)
        if int(message.get("group_id", 0)) != self.group_id:
            raise FeatureError("只能撤回当前群引用的消息。")
        await self.bot.delete_msg(message_id=self.reply_id)
        return "已撤回引用消息。"

    async def review_request(self, approve: bool, reason: str) -> str:
        await self.authorize()
        if self.reply_id is None:
            raise FeatureError("请引用机器人发出的加群申请通知。")
        message = await self.bot.get_msg(message_id=self.reply_id)
        if (
            int(message.get("group_id", 0)) != self.group_id
            or str(message.get("sender", {}).get("user_id")) != self.bot.self_id
        ):
            raise FeatureError("只能处理当前群由机器人发出的申请通知。")
        text = str(message.get("raw_message") or message.get("message") or "")
        flag = re.search(r"f\{(\w+)\}", text)
        kind = re.search(r"t\{(add|invite)\}", text)
        if not flag or not kind:
            raise FeatureError("引用消息不包含有效的申请记录。")
        await self.bot.set_group_add_request(
            flag=flag.group(1), sub_type=kind.group(1), approve=approve, reason=reason
        )
        return "已接受申请。" if approve else "已拒绝申请。"
