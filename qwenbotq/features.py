# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""The application composition: dependencies and optional feature gates."""

from config import Config

from .core import Component


def get_components(config: Config) -> tuple[Component, ...]:
    # Declaration order is stable; the lifecycle resolves dependencies first.
    # Help follows the same feature order as the existing command menu.
    return (
        Component("lognotice", "qwenbotq.lognotice"),
        Component("messaging", "qwenbotq.bot_utils", plugin=False),
        Component("database", "qwenbotq.database.core", plugin=False),
        Component("fileserver", "qwenbotq.fileserver"),
        Component("alconna", "nonebot_plugin_alconna"),
        Component("scheduler", "nonebot_plugin_apscheduler"),
        Component("help", "qwenbotq.help", ("messaging",)),
        Component("binding", "qwenbotq.binding", ("database", "alconna", "messaging")),
        Component(
            "usersystem", "qwenbotq.usersystem", ("database", "alconna", "messaging")
        ),
        Component(
            "imagesearch",
            "qwenbotq.imagesearch",
            ("database", "fileserver", "alconna", "messaging"),
        ),
        Component("superuser", "qwenbotq.superuser", ("alconna", "messaging")),
        Component(
            "imagecache",
            "qwenbotq.imagecache",
            ("database", "fileserver", "scheduler", "messaging"),
        ),
        Component(
            "ai",
            "qwenbotq.ai",
            ("database", "alconna", "messaging"),
            enabled=config.ai is not None,
        ),
        Component(
            "bilinotice",
            "qwenbotq.bilinotice",
            ("database", "scheduler"),
            enabled=config.focus is not None,
        ),
    )
