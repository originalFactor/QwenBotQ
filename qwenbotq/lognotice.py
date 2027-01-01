# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Log alerts with loop-owned deduplication and explicit shutdown."""

import asyncio
from collections import deque
from time import monotonic

from nonebot import get_bot
from nonebot.log import logger

from .application import runtime
from .settings import config

_MODULE_NAME = __name__
_DEDUP_WINDOW = 5.0
_loop: asyncio.AbstractEventLoop | None = None
_sink_id: int | None = None
_recent: deque[tuple[str, str, float]] = deque()
_tasks: set[asyncio.Task[None]] = set()


def _should_dedup(name: str, message: str) -> bool:
    # Called only on the event loop, including logs emitted from worker threads.
    now = monotonic()
    while _recent and now - _recent[0][2] > _DEDUP_WINDOW:
        _recent.popleft()
    if any(n == name and m == message for n, m, _ in _recent):
        return True
    _recent.append((name, message, now))
    return False


async def _forward(level: str, name: str, message: str) -> None:
    try:
        bot = get_bot()
    except ValueError:
        return
    text = f"[日志告警] {level} | {name}\n{message}"
    for sid in config.supermgr_ids:
        if not sid:
            continue
        try:
            await bot.send_msg(user_id=int(sid), message=text)
        except Exception:
            # Sending failures must never produce another forwarding attempt.
            pass


def _is_self_log(record) -> bool:
    name = record["name"] or ""
    return name == _MODULE_NAME or name.startswith(_MODULE_NAME + ".")


def _schedule(level: str, name: str, message: str) -> None:
    if _loop is None or _should_dedup(name, message):
        return
    task = asyncio.create_task(_forward(level, name, message))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _sink(message) -> None:
    record = message.record
    loop = _loop
    if loop is None or _is_self_log(record):
        return
    text = record["message"]
    if (exc := record["exception"]) is not None:
        text += f"\n{exc.type.__name__}: {exc.value}"
    try:
        loop.call_soon_threadsafe(
            _schedule, record["level"].name, record["name"] or "", text
        )
    except RuntimeError:
        # The event loop may have closed between receiving and scheduling a log.
        pass


@runtime.on_startup("lognotice")
async def _register_log_sink() -> None:
    global _loop, _sink_id
    _loop = asyncio.get_running_loop()
    _sink_id = logger.add(
        _sink, level="WARNING", filter=lambda record: not _is_self_log(record)
    )
    logger.info("日志告警已启用：WARNING 及以上日志将自动转发到超管私聊")


@runtime.on_shutdown("lognotice")
async def _unregister_log_sink() -> None:
    global _loop, _sink_id
    _loop = None
    if _sink_id is not None:
        logger.remove(_sink_id)
        _sink_id = None
    tasks = tuple(_tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _tasks.clear()
    _recent.clear()
