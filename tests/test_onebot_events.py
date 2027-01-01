# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Private typing notices survive the adapter's group-notify fallback."""

from loguru import logger
from nonebot.adapters.onebot.v11 import Adapter
from nonebot.adapters.onebot.v11.event import NoticeEvent
import pytest


@pytest.mark.parametrize("event_type", [1, 2])
def test_private_input_status_is_preserved_without_group_id(event_type):
    payload = {
        "time": 1800000000,
        "self_id": 100,
        "post_type": "notice",
        "notice_type": "notify",
        "sub_type": "input_status",
        "user_id": 123,
        "event_type": event_type,
        "status_text": "对方正在输入...",
    }
    errors = []
    sink = logger.add(lambda message: errors.append(message), level="ERROR")
    try:
        event = Adapter.json_to_event(payload)
    finally:
        logger.remove(sink)

    assert isinstance(event, NoticeEvent)
    assert event.get_event_name() == "notice.notify.input_status"
    assert event.model_dump() == payload
    assert not errors
