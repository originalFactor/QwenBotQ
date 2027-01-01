# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Paragraph delivery for the optional streamed-body interaction mode."""

import re
from collections.abc import Awaitable, Callable

from .types import HarnessEvent

_PARAGRAPH_BREAK = re.compile(r"\r?\n[ \t]*\r?\n")


class ParagraphSender:
    def __init__(self, send: Callable[[str], Awaitable[None]]) -> None:
        self.send = send
        self.pending = ""

    async def flush(self) -> None:
        text, self.pending = self.pending.strip(), ""
        if text:
            await self.send(text)

    async def __call__(self, event: HarnessEvent) -> None:
        if event.kind == "text_delta":
            self.pending += event.text
            while match := _PARAGRAPH_BREAK.search(self.pending):
                text = self.pending[: match.start()].strip()
                self.pending = self.pending[match.end() :]
                if text:
                    await self.send(text)
        elif event.kind in ("tool_call", "answer"):
            # A model_response can still select abort. Flush its tail only once
            # a regular tool executes or the final answer has been accepted.
            await self.flush()
        elif event.kind == "aborted":
            self.pending = ""
