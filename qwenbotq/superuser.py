from typing import Annotated
from datetime import timedelta
from pytimeparse2 import parse
from nonebot_plugin_alconna import Alconna, Option, on_alconna, Args, Match, At, Query
from nonebot.permission import SUPERUSER
from nonebot.adapters.onebot.v11.permission import GROUP_ADMIN, GROUP_OWNER
from nonebot.adapters.onebot.v11.event import (
    GroupMessageEvent,
    GroupRequestEvent,
    MessageEvent,
)
from nonebot.adapters.onebot.v11.bot import Bot
from nonebot.matcher import Matcher
from nonebot import on_command, on_request
from nonebot.params import Depends
from .bot_utils import nick_getter, nick_getter_type, at_sender
from .application import Help
from .services.group import GroupService
from .services.contracts import FeatureError
from .settings import config

Help.append_superuser_help("""
【管理命令】
禁言 @用户 [原因] [-d 时长] — 禁言用户（默认1小时，0秒解除禁言）
踢出 @用户 [原因] [-b] — 踢出用户（-b 并封禁）
处理申请 approve|reject [原因] — 处理加群申请（需回复申请消息）
撤回消息 — 撤回消息（发送即撤回本身；若回复消息则一并撤回回复的消息）
""")

get_user_args = Args["user?", At]["user_id?", int]
reason_args = Args["reason?", str]
duration_option = Option("--duration|-d", Args["v", str])


@Depends
async def parse_user(
    user: Match[At], user_id: Match[int], event: GroupMessageEvent, matcher: Matcher
) -> int:
    if user.available:
        return int(user.result.target)
    if user_id.available:
        return user_id.result
    if event.reply:
        return int(event.reply.sender.user_id or 0)
    await matcher.finish("请指定要操作的用户", at_sender=at_sender(event))


@Depends
def parse_reason(reason: Match[str]) -> str:
    return reason.available and reason.result or "无"


@Depends
def parse_duration(duration: Query[str] = Query("duration.v")) -> str:
    return duration.available and duration.result or "1h"


class AdminPower:
    def __init__(self, service: GroupService, message_id: int):
        self.service = service
        self.message_id = message_id

    async def mute(self, user_id: int, duration: str):
        seconds = parse(duration)
        if seconds is None:
            raise FeatureError("无法识别禁言时长。")
        if isinstance(seconds, timedelta):
            seconds = seconds.total_seconds()
        await self.service.mute(str(user_id), int(seconds))
        return int(seconds)

    async def kick(self, user_id: int, ban: bool = False):
        await self.service.kick(str(user_id), ban)

    async def process_request(self, approve: bool, reason: str | None = None):
        await self.service.review_request(approve, reason or "无")

    async def delete_message(self, message_id: int):
        if message_id == self.message_id:
            await self.service.authorize()
            await self.service.bot.delete_msg(message_id=message_id)
        else:
            await self.service.retract()


@Depends
async def admin(event: GroupMessageEvent, bot: Bot, matcher: Matcher) -> AdminPower:
    service = GroupService(
        event.group_id,
        event.get_user_id(),
        bot,
        is_superuser=event.get_user_id() in config.supermgr_ids,
        reply_id=event.reply.message_id if event.reply else None,
    )
    try:
        await service.authorize()
    except FeatureError as error:
        await matcher.finish(str(error), at_sender=at_sender(event))
    return AdminPower(service, event.message_id)


mute_alconna = Alconna("禁言", get_user_args, reason_args, duration_option)
mute_matcher = on_alconna(
    mute_alconna, permission=SUPERUSER | GROUP_ADMIN | GROUP_OWNER
)


@mute_matcher.handle()
async def mute(
    admin: Annotated[AdminPower, admin],
    user: Annotated[int, parse_user],
    reason: Annotated[str, parse_reason],
    duration: Annotated[str, parse_duration],
    nick_getter: Annotated[nick_getter_type, nick_getter()],
    event: MessageEvent,
):
    try:
        duration_seconds = await admin.mute(user, duration)
    except FeatureError as error:
        await mute_matcher.finish(str(error), at_sender=at_sender(event))
    nick = await nick_getter(str(user))
    if duration_seconds > 0:
        await mute_matcher.finish(
            f"已禁言 {nick}({user}) {duration_seconds} 秒\n" f"原因：{reason}",
            at_sender=at_sender(event),
        )
    else:
        await mute_matcher.finish(
            f"已解除禁言 {nick}({user})\n" f"原因：{reason}", at_sender=at_sender(event)
        )


kick_alconna = Alconna("踢出", get_user_args, reason_args, Option("--ban|-b"))
kick_matcher = on_alconna(
    kick_alconna, permission=SUPERUSER | GROUP_ADMIN | GROUP_OWNER
)


@kick_matcher.handle()
async def kick(
    admin: Annotated[AdminPower, admin],
    user: Annotated[int, parse_user],
    reason: Annotated[str, parse_reason],
    nick_getter: Annotated[nick_getter_type, nick_getter()],
    event: MessageEvent,
    ban=Query("ban"),
):
    try:
        await admin.kick(user, ban.available)
    except FeatureError as error:
        await kick_matcher.finish(str(error), at_sender=at_sender(event))
    await kick_matcher.finish(
        f"已踢出 {await nick_getter(str(user))}({user})"
        f"{'并封禁' if ban.available else ''}\n"
        f"原因：{reason}",
        at_sender=at_sender(event),
    )


request_matcher = on_request()


@request_matcher.handle()
async def group_request(
    event: GroupRequestEvent, nick_getter: Annotated[nick_getter_type, nick_getter()]
):
    nick = await nick_getter(str(event.user_id))
    await request_matcher.finish(
        f"f{{{event.flag}}}t{{{event.sub_type}}}\n"
        f"{nick}({event.user_id}) 加群申请\n"
        "回复并发送 处理申请 approve 接受申请，处理申请 reject [reason] 拒绝申请"
    )


process_alconna = Alconna("处理申请", Args["tp?", str], Args["reason?", str])
process_matcher = on_alconna(
    process_alconna, permission=SUPERUSER | GROUP_ADMIN | GROUP_OWNER
)


@process_matcher.handle()
async def process_request(
    admin: Annotated[AdminPower, admin],
    tp: Match[str],
    reason: Match[str],
    event: GroupMessageEvent,
):
    # check if reply
    if not event.reply:
        await process_matcher.finish("请回复申请消息", at_sender=at_sender(event))

    # check if tp is approve or reject
    if not tp.available or tp.result not in ("approve", "reject"):
        await process_matcher.finish(
            "\n用法：处理申请 approve|reject [原因]\n请先回复一条加群申请消息",
            at_sender=at_sender(event),
        )
    approve = tp.result == "approve"
    r = reason.available and reason.result or "无"

    try:
        await admin.process_request(approve, r)
    except FeatureError as error:
        await process_matcher.finish(str(error), at_sender=at_sender(event))
    await process_matcher.finish(
        f"已{'接受' if approve else '拒绝'}申请\n" f"原因：{r}",
        at_sender=at_sender(event),
    )


delete_matcher = on_command("撤回消息")


@delete_matcher.handle()
async def delete(admin: Annotated[AdminPower, admin], event: GroupMessageEvent):
    try:
        if event.reply:
            await admin.delete_message(event.reply.message_id)
        await admin.delete_message(event.message_id)
    except FeatureError as error:
        await delete_matcher.finish(str(error), at_sender=at_sender(event))
    await delete_matcher.finish()
