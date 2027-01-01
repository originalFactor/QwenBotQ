# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Local-only lifecycle probe, invoked by test_runtime in a fresh process."""

import asyncio
from importlib.util import find_spec
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import nonebot
from beanie import Document
from nonebot.adapters.onebot.v11 import Adapter, Bot
from nonebot.exception import IgnoredException

SCENARIO = sys.argv[1]
FULL = SCENARIO in {
    "full",
    "deepseek",
    "deepseek_shared_gateway",
    "ai_startup_failure",
    "feature_services",
}
nonebot.init(
    driver="~aiohttp", superusers={"123"}, log_level="ERROR", onebot_ws_urls=[]
)
driver = nonebot.get_driver()
driver.register_adapter(Adapter)

# Never read or modify a developer's deployment config or contact a real API.
import config
from config.loader import defaults_for

config._data = {"fileserver": {"file_server_port": 0}}
if FULL:
    config._data.update(
        ai={
            "apis": {"test": {"base": "http://127.0.0.1:9/v1", "token": "test"}},
            "models": {"test": {"api_id": "test", "model_id": "test"}},
            "models_dev": {"enable": False},
        },
        focus={"sessdata": "test", "subscribes": []},
        imagesearch={"exhentai_cookies": "a=one; b=two=three; "},
        # Old sections are ignored even when their former schema is invalid.
        lottery="removed",
        blackjack="removed",
    )
if SCENARIO in {"deepseek", "deepseek_shared_gateway"}:
    config._data["ai"]["apis"]["test"]["provider"] = (
        "deepseek" if SCENARIO == "deepseek" else "openai"
    )
    config._data["ai"]["models"]["test"].update(
        protocol="responses", server_tools=["deepseek_web_search", "deepseek_read_url"]
    )
    config._data["ai"]["tools"] = {
        "deepseek": {"base": "http://127.0.0.1:9/v1", "token": "test"}
    }
    if SCENARIO == "deepseek_shared_gateway":
        config._data["ai"]["models"]["regular"] = {
            "api_id": "test",
            "model_id": "regular-model",
        }

reserved_socket = None
if SCENARIO == "fileserver_failure":
    reserved_socket = socket.socket()
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        reserved_socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    reserved_socket.bind(("0.0.0.0", 0))
    reserved_socket.listen(1)
    config._data["fileserver"]["file_server_port"] = reserved_socket.getsockname()[1]


class ForeignDocument(Document):
    value: str


load_plugin = nonebot.load_plugin


def simulated_load(module):
    if SCENARIO == "help_import_failure" and module == "qwenbotq.help":
        return None
    if (
        SCENARIO == "scheduler_import_failure"
        and module == "nonebot_plugin_apscheduler"
    ):
        return None
    result = load_plugin(module)
    if SCENARIO == "feature_import_failure" and module == "qwenbotq.imagesearch":
        # Keep real matchers/help from a completed import, then report failure.
        # This also exercises leftovers from a partially failed plugin import.
        return None
    return result


nonebot.load_plugin = simulated_load
assert load_plugin("autoupdate") is not None
assert not any(name.startswith("qwenbotq") for name in sys.modules)
assert load_plugin("qwenbotq") is not None

from qwenbotq.application import Help, runtime
from qwenbotq import bot_utils, fileserver, lognotice
from qwenbotq.bootstrap import require_ready_component
from qwenbotq.core import Phase
from qwenbotq.database import core as database
from qwenbotq.usersystem import SignMatcher

removed_features = {"lottery", "blackjack"}
assert removed_features.isdisjoint(config.Config.model_fields)
assert removed_features.isdisjoint(defaults_for(config.Config))
assert removed_features.isdisjoint(runtime.snapshot())
for module_name in (
    "config.lottery",
    "config.blackjack",
    "qwenbotq.lottery",
    "qwenbotq.blackjack",
    "qwenbotq.blackjack_logic",
    "qwenbotq.database.lottery",
):
    assert find_spec(module_name) is None
assert all(model.__name__ != "LotteryTicket" for model in database.DOCUMENT_MODELS)

assert database.Mongo._client is None
assert fileserver.runner is None
assert lognotice._sink_id is None
assert not Path("downloads").exists()
original_send_handler = getattr(Bot, "send_handler")
registered_models = []


async def initialize_beanie(db, *, document_models):
    registered_models.extend(document_models)
    if SCENARIO == "database_failure":
        raise ConnectionError("simulated database unavailable")


database.init_beanie = initialize_beanie
database.cleanup_obsolete_data = AsyncMock()
fake_bot = SimpleNamespace(send_msg=AsyncMock())
lognotice.get_bot = lambda: fake_bot
ai_client = None

if FULL:
    import qwenbotq.ai.integration as ai_integration
    from qwenbotq.ai import get_harness

    if SCENARIO == "ai_startup_failure":

        async def fail_metadata(*args):
            global ai_client
            ai_client = ai_integration._http_client
            raise RuntimeError("simulated metadata failure")

        ai_integration.autofill_models = fail_metadata


async def assert_guard(matcher, ready):
    try:
        await require_ready_component(matcher())
    except IgnoredException:
        assert not ready
    else:
        assert ready


async def main():
    global ai_client
    await assert_guard(SignMatcher, False)
    await driver._lifespan.startup()
    try:
        assert set(registered_models) == set(database.DOCUMENT_MODELS)
        assert ForeignDocument not in registered_models
        assert runtime.is_ready("lognotice")
        assert runtime.is_ready("messaging")
        assert runtime.is_ready("help") == (SCENARIO != "help_import_failure")
        assert runtime.is_ready("superuser")
        assert getattr(Bot, "send_handler") is bot_utils._send
        assert runtime.state("ai").phase is (
            Phase.FAILED
            if SCENARIO == "ai_startup_failure"
            else Phase.READY if FULL else Phase.DISABLED
        )
        assert runtime.state("bilinotice").phase is (
            Phase.READY if FULL else Phase.DISABLED
        )
        if SCENARIO == "database_failure":
            assert runtime.state("database").phase is Phase.FAILED
            assert database.Mongo._client is None
            for name in (
                "binding",
                "usersystem",
                "imagesearch",
                "imagecache",
            ):
                assert runtime.state(name).phase is Phase.BLOCKED
            assert "签到" not in Help.get_help(True)
        elif SCENARIO == "fileserver_failure":
            assert runtime.state("fileserver").phase is Phase.FAILED
            assert fileserver.runner is None
            assert runtime.state("imagesearch").phase is Phase.BLOCKED
            assert runtime.state("imagecache").phase is Phase.BLOCKED
            assert runtime.is_ready("usersystem")
        elif SCENARIO == "feature_import_failure":
            assert runtime.state("imagesearch").phase is Phase.FAILED
            assert "搜本子" not in Help.get_help(True)
            from qwenbotq.imagesearch import DownloadBookMatcher

            await assert_guard(DownloadBookMatcher, False)
        elif SCENARIO == "scheduler_import_failure":
            assert runtime.state("scheduler").phase is Phase.FAILED
            assert runtime.state("imagecache").phase is Phase.BLOCKED
            assert "qwenbotq.imagecache" not in sys.modules
        elif SCENARIO == "help_import_failure":
            assert runtime.state("help").phase is Phase.FAILED
            assert runtime.is_ready("usersystem")
            assert "签到" in Help.get_help()
            assert "qwenbotq.help" not in sys.modules
        else:
            assert all(
                state.phase in (Phase.READY, Phase.DISABLED, Phase.FAILED)
                for state in runtime.snapshot().values()
            )
            if SCENARIO != "ai_startup_failure":
                assert all(
                    state.phase in (Phase.READY, Phase.DISABLED)
                    for state in runtime.snapshot().values()
                )

        await assert_guard(SignMatcher, runtime.is_ready("usersystem"))
        assert "禁言" not in Help.get_help()
        assert "禁言" in Help.get_help(True)
        assert ("更改模型" in Help.get_help()) == runtime.is_ready("ai")
        for command in (
            "购买奖号",
            "我的奖号",
            "!forcedraw",
            "开始游戏",
            "加入游戏",
            "结束匹配",
            "要牌",
            "停牌",
            "加倍",
            "取消对局",
        ):
            assert command not in Help.get_help(True)
        if SCENARIO != "scheduler_import_failure":
            from nonebot_plugin_apscheduler import scheduler

            assert scheduler.get_job("daily_lottery_draw") is None
            assert scheduler.get_job("blackjack_room_sweeper") is None
        if runtime.is_ready("imagesearch"):
            from qwenbotq.imagesearch import cookies_format

            assert cookies_format("") == {}
            assert cookies_format("a=one; b=two=three; ") == {
                "a": "one",
                "b": "two=three",
            }
        if SCENARIO == "ai_startup_failure":
            assert ai_client is not None and ai_client.is_closed
            assert ai_integration._http_client is None
        elif FULL:
            ai_client = ai_integration._http_client
            assert get_harness() is ai_integration._harness
            from pydantic_ai.models.test import TestModel
            from qwenbotq.ai import HarnessEvent, ModelSpec, RunRequest
            from qwenbotq.ai.history import decode_history
            from qwenbotq.database.sessioncontext import SessionContext
            from qwenbotq.ai.plugin import LLMMatcher, ModelLogger

            await assert_guard(LLMMatcher, True)
            send = AsyncMock(side_effect=[{"message_id": 2}, {"message_id": 3}])
            with patch.object(LLMMatcher, "send", send):
                reply = ModelLogger()
                await reply(HarnessEvent("text_delta", "u1", text="首段\n\n末段"))
                send.assert_not_awaited()
                await reply(HarnessEvent("model_response", "u1"))
                send.assert_not_awaited()
                await reply(HarnessEvent("answer", "u1", text="首段\n\n末段"))
                await reply(HarnessEvent("completed", "u1", text="正文不能发出"))
                send.assert_not_awaited()
                send.reset_mock()
                reply = ModelLogger()
                await reply(HarnessEvent("text_delta", "u1", text="不应发送"))
                await reply(HarnessEvent("context_compacted", "u1"))
                await reply(HarnessEvent("aborted", "u1"))
                send.assert_not_awaited()
            record = SimpleNamespace(
                messages=[{"role": "user", "content": "旧对话"}],
                message_format="openai",
                total_tokens=5,
                expires_at=None,
                save=AsyncMock(),
                delete=AsyncMock(),
            )
            harness = get_harness()
            if SCENARIO in {"deepseek", "deepseek_shared_gateway"}:
                from pydantic_ai.models.deepseek import DeepSeekResponsesModel
                from qwenbotq.ai import DeepSeekWebClient

                assert isinstance(harness.models["test"].model, DeepSeekResponsesModel)
                assert len(harness.models["test"].native_tools) == 2
                dependencies = harness.dependencies(
                    RunRequest("u1", "1", "test", "test")
                )
                assert dependencies.deepseek_search is dependencies.fetch
                assert isinstance(dependencies.fetch, DeepSeekWebClient)
                assert dependencies.fetch.http is ai_client
                if SCENARIO == "deepseek_shared_gateway":
                    from pydantic_ai.models.openai import OpenAIChatModel

                    assert type(harness.models["regular"].model) is OpenAIChatModel
                    assert harness.models["regular"].native_tools == ()
            assert "qq-context" in (
                harness.skills.toolset.tools["read_skill"].description or ""
            )
            harness.models["test"] = ModelSpec(
                TestModel(custom_output_text="离线回答", call_tools=[])
            )
            with patch.object(SessionContext, "get", AsyncMock(return_value=record)):
                await harness.store.load("u1")
                assert record.message_format == "openai"
                record.save.assert_not_awaited()
                result = await harness.run(RunRequest("u1", "1", "test", "继续"))
                assert result.output == "离线回答"
                assert record.message_format == "pydantic-ai"
                assert len(decode_history(record.messages, record.message_format)) >= 2
                await harness.clear("u1")
                record.delete.assert_awaited_once()
            if SCENARIO == "feature_services":
                from service_probe import verify_services
                from message_probe import verify_message_adapters

                await verify_services()
                await verify_message_adapters()

        # The real file runner should serve the same directory the features use.
        if runtime.is_ready("fileserver"):
            from aiohttp import ClientSession

            assert fileserver.runner is not None
            server = next(iter(fileserver.runner.sites))
            assert isinstance(server._server, asyncio.Server)
            port = server._server.sockets[0].getsockname()[1]
            Path("downloads/probe.txt").write_text("ready", encoding="utf-8")
            async with ClientSession() as client:
                async with client.get(f"http://127.0.0.1:{port}/probe.txt") as response:
                    assert response.status == 200
                    assert await response.text() == "ready"

        # Emit from a worker thread and assert loop-owned deduplication.
        await asyncio.sleep(0)
        fake_bot.send_msg.reset_mock()

        def emit_warning():
            for _ in range(2):
                nonebot.logger.warning("runtime probe warning")

        await asyncio.to_thread(emit_warning)
        for _ in range(4):
            await asyncio.sleep(0)
        assert fake_bot.send_msg.await_count == 1
    finally:
        await driver._lifespan.shutdown()
        if reserved_socket is not None:
            reserved_socket.close()

    assert database.Mongo._client is None
    assert fileserver.runner is None
    assert lognotice._sink_id is None
    assert not lognotice._tasks
    assert getattr(Bot, "send_handler") is original_send_handler
    if ai_client is not None:
        assert ai_client.is_closed
    if FULL:
        try:
            get_harness()
        except RuntimeError:
            pass
        else:
            raise AssertionError("AI harness stayed bound after shutdown")
    await runtime.stop()
    await assert_guard(SignMatcher, False)
    assert not any(runtime.is_ready(name) for name in runtime.order)


if sys.platform == "win32":
    asyncio.set_event_loop_policy(getattr(asyncio, "WindowsSelectorEventLoopPolicy")())
asyncio.run(main())
print("Runtime scenario passed:", SCENARIO)
