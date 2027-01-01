# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Trusted invocation shortcuts shared by the harness and its native tools."""

from dataclasses import dataclass

from ..services.contracts import ChatMessage, InvocationContext


@dataclass(frozen=True)
class HarnessContext:
    """Identity and message scope supplied by the caller, never by tool arguments.

    Create a fresh context for each invocation, including when two users share
    the same group session. An absent invocation grants no bot authority.
    """

    session_id: str
    user_id: str
    invocation: InvocationContext | None = None

    @property
    def group_id(self) -> str | None:
        return self.session_id[1:] if self.session_id.startswith("g") else None

    @property
    def bot_id(self) -> str | None:
        return self.invocation.bot_id if self.invocation is not None else None

    @property
    def is_superuser(self) -> bool:
        return self.invocation is not None and self.invocation.is_superuser

    @property
    def is_group_admin(self) -> bool:
        return self.invocation is not None and self.invocation.is_group_admin

    @property
    def unsafe_allowed(self) -> bool:
        return self.session_id.startswith("u") or (
            self.group_id is not None
            and self.invocation is not None
            and self.invocation.unsafe_allowed
        )

    @property
    def message_id(self) -> int | None:
        return self.invocation.message_id if self.invocation is not None else None

    @property
    def reply_id(self) -> int | None:
        return self.invocation.reply_id if self.invocation is not None else None

    @property
    def message_anchor(self) -> ChatMessage | None:
        return self.invocation.message_anchor if self.invocation is not None else None

    @property
    def quoted_message(self) -> ChatMessage | None:
        return self.invocation.quoted_message if self.invocation is not None else None
