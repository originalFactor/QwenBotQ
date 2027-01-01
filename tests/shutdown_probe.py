# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Exercise the real entry point and OneBot shutdown without deployment services."""

import asyncio
import sys
from typing import cast

import nonebot
from nonebot.adapters.onebot.v11 import Adapter
from nonebot.drivers.none import Driver as NoneDriver

SCENARIO = sys.argv[1]
nonebot.init(
    _env_file=(),
    driver="~aiohttp+~websockets",
    onebot_ws_urls=[],
    onebot_access_token="test",
    superusers=set(),
    log_level="ERROR",
)

# Importing the entry point registers the adapter without loading either plugin.
import bot

driver = cast(NoneDriver, bot.driver)
adapter = nonebot.get_adapter(Adapter)
events = []
connection_task = None


@driver.on_startup
async def start_connection():
    global connection_task
    started = asyncio.Event()
    closing = asyncio.Event()

    async def connection():
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            events.append("connection:closing")
            closing.set()
            if SCENARIO == "force":
                await asyncio.Event().wait()
            events.append("connection:closed")

    async def force_exit():
        await closing.wait()
        driver.exit(force=True)

    connection_task = asyncio.create_task(connection())
    adapter.tasks.add(connection_task)
    await started.wait()
    if SCENARIO == "force":
        driver._lifespan.task_group.start_soon(force_exit)


@driver._lifespan.on_ready
async def request_exit():
    # Let startup finish before asking the real driver to shut down.
    asyncio.get_running_loop().call_soon(driver.exit)


@driver.on_shutdown
def sync_shutdown():
    events.append("sync:shutdown")


@driver.on_shutdown
async def async_shutdown():
    events.append("async:shutdown")


driver.run()
assert driver._lifespan._task_group is None
assert connection_task is not None and connection_task.done()
assert events[:2] == ["async:shutdown", "sync:shutdown"]
assert "connection:closing" in events
assert ("connection:closed" in events) == (SCENARIO != "force")
