# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Checks message adapters inside an already loaded, offline NoneBot runtime."""

from unittest.mock import AsyncMock, Mock, patch

import nonebot
from nonebot.adapters.onebot.v11 import Adapter, Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import GroupMessageEvent
from pydantic_ai import RunContext
from pydantic_ai.messages import ImageUrl
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage


async def verify_message_adapters():
    from qwenbotq.ai import InvocationContext, RunRequest, business_toolset
    from qwenbotq.ai import dependencies
    from qwenbotq.ai.plugin import (
        build_user_content,
        describe_event,
        ModelLogger,
        LLMMatcher,
    )
    from qwenbotq.ai.types import HarnessEvent
    from qwenbotq.services.onebot_messages import OneBotMessageSource
    from qwenbotq.services.messages import MessageService
    from nonebot.message import _event_preprocessors

    bot = Bot(nonebot.get_adapter(Adapter), "100")
    current = MessageSegment.reply(40) + MessageSegment.at(100) + "看一下"
    current += MessageSegment.image("https://example.com/current.png")
    quoted = MessageSegment.reply(30) + "第一层引用"
    quoted += MessageSegment.at(9)
    quoted += MessageSegment.image("https://example.com/quote.png")
    event = GroupMessageEvent.model_validate(
        dict(
            time=1800000000,
            self_id=100,
            post_type="message",
            message_type="group",
            sub_type="normal",
            message_id=50,
            user_id=7,
            group_id=3,
            message=current,
            original_message=current.copy(),
            raw_message=str(current),
            font=0,
            sender={"user_id": 7, "nickname": "用户", "role": "member"},
            reply=dict(
                time=1799999999,
                message_type="group",
                message_id=40,
                real_id=40,
                sender={"user_id": 8},
                message=quoted,
            ),
        )
    )
    prompt = build_user_content(event, event.get_plaintext())
    assert isinstance(prompt, list) and isinstance(prompt[0], str)
    assert '"message_id":50' in prompt[0] and '"reply_id":40' in prompt[0]
    assert '"message_id":40' in prompt[0] and '"reply_id":30' in prompt[0]
    assert '"message_id":30' not in prompt[0]
    assert "第一层引用" in prompt[0] and '"sender_id":"8"' in prompt[0]
    assert [part.url for part in prompt[1:] if isinstance(part, ImageUrl)] == [
        "https://example.com/current.png",
        "https://example.com/quote.png",
    ]
    assert isinstance(
        build_user_content(event, "仅文本模型", include_images=False), str
    )
    assert not any(
        p.call.__module__ == "qwenbotq.ai.message_log" for p in _event_preprocessors
    )
    anchor, quoted_message = describe_event(event)
    assert anchor.message_id == 50 and anchor.reply_id == 40
    assert quoted_message is not None and quoted_message.reply_id == 30

    request = RunRequest(
        "g3",
        "7",
        "test",
        "聊天",
        context=InvocationContext(
            "100", message_id=50, message_anchor=anchor, quoted_message=quoted_message
        ),
    )
    with patch.object(dependencies, "get_bot", return_value=bot):
        deps = dependencies.build_dependencies(request, None)
        assert isinstance(deps.messages, MessageService)
        assert deps.messages.session_id == "g3"
        assert isinstance(deps.messages.source, OneBotMessageSource)
        assert deps.messages.source.anchor == anchor
        assert (await deps.messages.get_message(40, 0)).reply_id == 30
        names = await business_toolset.get_tools(
            RunContext(
                deps=deps,
                model=TestModel(),
                usage=RunUsage(),
            )
        )
        assert {"send", "get_message", "get_recent_messages"} <= names.keys()

    send = AsyncMock()
    info = Mock()
    with patch.object(LLMMatcher, "send", send), patch(
        "qwenbotq.ai.plugin.logger.info", info
    ):
        observer = ModelLogger()
        await observer(HarnessEvent("text_delta", "g3", text="日志中的"))
        await observer(HarnessEvent("text_delta", "g3", text="完整正文"))
        await observer(HarnessEvent("model_response", "g3"))
        assert info.call_args.args[2] == "日志中的完整正文"
        for kind in ("answer", "completed", "context_compacted", "aborted"):
            await observer(HarnessEvent(kind, "g3", text="不发送"))
        send.assert_not_awaited()
