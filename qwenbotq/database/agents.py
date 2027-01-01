# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

from pydantic import Field
from beanie import Document

from config.ai import AgentLike

from .utils import noid


class Agent(Document, AgentLike):
    "AI Agent"

    id: str = Field(default_factory=noid)
    owner: str = ""
