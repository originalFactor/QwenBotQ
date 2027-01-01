# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Exercise real NoneBot loading and lifecycle in isolated interpreter processes."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_python(arguments, cwd):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYDANTIC_AI_NO_BANNER"] = "1"
    env["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"
    return subprocess.run(
        [sys.executable, "-X", "utf8", *arguments],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def test_plain_core_import_has_no_bot_or_configuration_side_effects(tmp_path):
    result = run_python(
        [
            "-c",
            "import sys; from pathlib import Path; import qwenbotq.core; import qwenbotq.ai; "
            "assert 'nonebot' not in sys.modules; "
            "assert 'config' not in sys.modules; "
            "assert not Path('config.yml').exists(); "
            "assert not Path('downloads').exists()",
        ],
        tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "scenario",
    [
        "default",
        "full",
        "deepseek",
        "deepseek_shared_gateway",
        "database_failure",
        "fileserver_failure",
        "feature_import_failure",
        "scheduler_import_failure",
        "help_import_failure",
        "ai_startup_failure",
        "feature_services",
    ],
)
def test_nonebot_runtime_scenarios(scenario, tmp_path):
    result = run_python([str(ROOT / "tests" / "runtime_probe.py"), scenario], tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
