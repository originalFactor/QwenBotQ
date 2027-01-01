# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT


"绑定相关"

from typing import Annotated

from nonebot_plugin_alconna import on_alconna
from arclet.alconna import Alconna
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Bot,
    MessageSegment,
)

from .database import User
from .bot_utils import (
    require,
    get_session_id,
    at_sender,
)
from .application import Help
from .utils import avatar
from .services.binding import BindingService
from .services.contracts import FeatureError

Help.append_help("""
【绑定系统】
今日老公 — 随机绑定今日老公
""")


WifeMatcher = on_alconna(Alconna("今日老公"), block=True)


@WifeMatcher.handle()
async def wife(user: Annotated[User, require()], event: GroupMessageEvent, bot: Bot):
    try:
        result = await BindingService(
            get_session_id(event), user.id, bot
        ).bind_partner()
    except FeatureError as error:
        await WifeMatcher.finish(str(error), at_sender=at_sender(event))
    await WifeMatcher.finish(
        "你今天的老公是："
        + MessageSegment.image(avatar(result.user_id))
        + f"{result.nickname} ({result.user_id})\n过期时间：{result.expire:%Y/%m/%d}\n"
        "\n今日关系已绑定，要好好珍惜哦！",
        at_sender=at_sender(event),
    )
