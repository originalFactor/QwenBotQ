# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Keep forced OneBot shutdown from leaking an AnyIO cancellation scope."""

import os
from pathlib import Path
import subprocess
import sys

import anyio
from nonebot.internal.driver._lifespan import Lifespan
import pytest

from nonebot_compat import install_shutdown_compat

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("scenario", ["normal", "force"])
def test_entry_point_shutdown(scenario, tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "tests" / "shutdown_probe.py"),
            scenario,
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "RuntimeWarning" not in result.stderr
    assert "Task was destroyed" not in result.stderr


def test_shutdown_hook_failure_releases_background_tasks():
    async def scenario():
        lifespan = Lifespan()
        install_shutdown_compat(lifespan)
        started = anyio.Event()
        stopped = anyio.Event()

        async def background():
            try:
                started.set()
                await anyio.sleep_forever()
            finally:
                stopped.set()

        @lifespan.on_shutdown
        async def fail():
            raise RuntimeError("shutdown hook failed")

        await lifespan.startup()
        lifespan.task_group.start_soon(background)
        await started.wait()
        with pytest.raises(RuntimeError, match="shutdown hook failed"):
            await lifespan.shutdown()
        assert lifespan._task_group is None
        assert stopped.is_set()

    anyio.run(scenario)
