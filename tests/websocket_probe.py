# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Exercise the documented driver against a local server's empty Ping."""

import asyncio
import json
from pathlib import Path

from aiohttp import WSMsgType, web
import nonebot
from nonebot.adapters.onebot.v11 import Adapter
from nonebot.adapters.onebot.v11.event import LifecycleMetaEvent
from nonebot.drivers import Request, WebSocketClientMixin

ROOT = Path(__file__).resolve().parents[1]

nonebot.init(
    _env_file=ROOT / ".env.example",
    onebot_ws_urls=[],
    onebot_access_token="test",
    superusers=set(),
    log_level="ERROR",
)


async def main():
    pong_received = asyncio.get_running_loop().create_future()
    payload = {
        "time": 1,
        "self_id": 123,
        "post_type": "meta_event",
        "meta_event_type": "lifecycle",
        "sub_type": "connect",
    }

    async def accept(request):
        socket = web.WebSocketResponse(autoping=False)
        await socket.prepare(request)
        try:
            await socket.ping(b"")
            response = await asyncio.wait_for(socket.receive(), timeout=5)
            assert response.type == WSMsgType.PONG
            assert response.data == b""
            pong_received.set_result(True)
            await socket.send_json(payload)
            await socket.receive()
        except Exception as exc:
            if not pong_received.done():
                pong_received.set_exception(exc)
        finally:
            await socket.close()
        return socket

    application = web.Application()
    application.router.add_get("/", accept)
    runner = web.AppRunner(application)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        driver = nonebot.get_driver()
        assert isinstance(driver, WebSocketClientMixin)
        request = Request("GET", f"ws://127.0.0.1:{port}/", timeout=5.0)
        async with driver.websocket(request) as socket:
            raw = await asyncio.wait_for(socket.receive(), timeout=5)
            assert await pong_received
            assert json.loads(raw) == payload
            event = Adapter.json_to_event(json.loads(raw))
            assert isinstance(event, LifecycleMetaEvent)
            assert event.self_id == 123
    finally:
        await runner.cleanup()


asyncio.run(main())
