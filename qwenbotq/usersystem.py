# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT


"Core module of QwenBotQ"

from datetime import date
from typing import Annotated

from arclet.alconna import Alconna, Args
from nonebot_plugin_alconna import on_alconna, At, Match
from nonebot.adapters.onebot.v11 import Bot, MessageSegment, MessageEvent

from .settings import config
from .bot_utils import (
    require,
    get_user,
    get_nick,
    get_session_id,
    at_sender,
)
from .database import User, buy_vip
from .application import Help
from .utils import avatar
from .services.users import UserService
from .services.contracts import FeatureError

Help.append_help("""
【用户系统】
签到 — 每日签到领取积分
用户信息 [@用户] — 查看用户信息
转账给 @用户 <积分数量> — 转账积分
积分榜 — 查看积分排名前10的用户（群聊显示群内排名）
""")


user_info_cmd = Alconna("用户信息", Args["target?", At])
GetInformationMatcher = on_alconna(user_info_cmd, block=True, use_origin=True)


@GetInformationMatcher.handle()
async def get_information(
    user: Annotated[User, require()],
    target: Match[At],
    bot: Bot,
    event: MessageEvent,
):
    "用户信息"
    if target.available:
        user = await get_user(target.result.target)
    user_nick = await get_nick(get_session_id(event), user.id, bot)
    if user.binded and user.binded.expire > date.today():
        cp = await get_user(user.binded.id)
        cp_info = (
            await get_nick(get_session_id(event), cp.id, bot),
            cp.id,
            user.binded.expire.strftime("%Y/%m/%d"),
        )
    else:
        cp_info = None

    await GetInformationMatcher.finish(
        f"\n{user.id}的用户信息：\n"
        f"昵称：{user_nick}\n"
        f"积分：{user.coins}\n\t"
        + (
            f"已签到\n\t失效日期：{user.sign_expire.strftime('%Y/%m/%d')}\n"
            if user.sign_expire > date.today()
            else "未签到\n"
        )
        + f"使用模型：{user.model}\n"
        "头像："
        + MessageSegment.image(avatar(user.id))
        + "本日老公："
        + (
            f"{cp_info[0]} ({cp_info[1]})\n" f"\t失效日期：{cp_info[2]}"
            if cp_info
            else "未绑定"
        ),
        at_sender=at_sender(event),
    )


SignMatcher = on_alconna(Alconna("签到"), block=True)


def user_service(event: MessageEvent, bot: Bot) -> UserService:
    return UserService(
        get_session_id(event),
        event.get_user_id(),
        bot,
        config.price.daily_sign_min_coins,
        config.price.daily_sign_max_coins,
    )


@SignMatcher.handle()
async def sign(user: Annotated[User, require()], event: MessageEvent, bot: Bot):
    result = await user_service(event, bot).sign_in()
    if result.already_signed:
        text = f"本日已签到！请勿重复签到！\n最近一次签到的过期时间：\n{result.expire:%Y/%m/%d}"
    else:
        text = f"签到成功！本次获得{result.awarded_coins}个积分\n过期时间：{result.expire:%Y/%m/%d}"
    await SignMatcher.finish(text, at_sender=at_sender(event))


transfer_cmd = Alconna("转账给", Args["target?", At]["amount?", int])
TransferMatcher = on_alconna(transfer_cmd, block=True, use_origin=True)


@TransferMatcher.handle()
async def transfer(
    user: Annotated[User, require()],
    target: Match[At],
    amount: Match[int],
    bot: Bot,
    event: MessageEvent,
):
    if not target.available or not amount.available:
        await TransferMatcher.finish(
            "用法：转账给 @目标用户 <积分数量>", at_sender=at_sender(event)
        )
    try:
        result = await user_service(event, bot).transfer(
            target.result.target, amount.result
        )
    except FeatureError as error:
        await TransferMatcher.finish(str(error), at_sender=at_sender(event))
    await TransferMatcher.finish(
        f"成功给\n{result.target_nickname} ({result.target_id})\n转账了{result.amount}积分！",
        at_sender=at_sender(event),
    )


CoinsRankMatcher = on_alconna(Alconna("积分榜"), block=True)


@CoinsRankMatcher.handle()
async def coins_rank(user: Annotated[User, require()], bot: Bot, event: MessageEvent):
    result = await user_service(event, bot).ranking()
    lines = [
        f"{entry.rank}. {entry.nickname}{' [我]' if entry.user_id == user.id else ''} — {entry.coins}积分"
        for entry in result.entries
    ]
    title = "群内积分榜 Top10" if result.scope == "group" else "积分榜 Top10"
    await CoinsRankMatcher.finish(
        f"【{title}】\n" + "\n".join(lines), at_sender=at_sender(event)
    )


set_vip_cmd = Alconna("!renewvip", Args["session_id?", str]["days?", int])
SetVipMatcher = on_alconna(set_vip_cmd, block=True)


@SetVipMatcher.handle()
async def set_vip(
    user: Annotated[User, require(superuser=True)],
    session_id: Match[str],
    days: Match[int],
    event: MessageEvent,
):
    "设置 AI VIP"

    if not session_id.available or not days.available:
        await SetVipMatcher.finish(
            "\n用法：!renewvip <会话ID> <天数>",
            at_sender=at_sender(event),
        )

    if days.result < 0:
        await SetVipMatcher.finish(
            "\n不允许设置负数的 VIP 续期！", at_sender=at_sender(event)
        )

    vip = await buy_vip(session_id.result, days.result)

    await SetVipMatcher.finish(
        f"\n已为用户 {session_id.result} 续期 VIP 到 {vip.expire.strftime('%Y/%m/%d')}",
        at_sender=at_sender(event),
    )
