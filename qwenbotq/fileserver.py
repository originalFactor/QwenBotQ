# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""HTTP file service; resources are allocated only during startup."""

from pathlib import Path

from aiohttp import web

from .application import runtime
from .settings import config

runner: web.AppRunner | None = None


def create_app() -> web.Application:
    app = web.Application()
    Path("downloads").mkdir(parents=True, exist_ok=True)
    app.router.add_static("/", "downloads")
    return app


@runtime.on_startup("fileserver")
async def _start() -> None:
    global runner
    runner = web.AppRunner(create_app())
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", config.fileserver.file_server_port)
    await site.start()


@runtime.on_shutdown("fileserver")
async def _stop() -> None:
    global runner
    if runner is not None:
        await runner.cleanup()
        runner = None
