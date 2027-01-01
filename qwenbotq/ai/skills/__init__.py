# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Runtime concepts and procedures exposed to the bot's agent on demand."""

from collections.abc import Sequence
from dataclasses import dataclass
from importlib.resources import files
import re
from typing import Any

from pydantic_ai import ModelRetry
from pydantic_ai.toolsets import FunctionToolset
from ruamel.yaml import YAML

_NAME = re.compile(r"[a-z][a-z0-9-]{0,63}")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    content: str

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"Invalid skill name: {self.name!r}")
        if not self.description.strip() or not self.content.strip():
            raise ValueError(f"Skill {self.name!r} needs a description and content")


class SkillLibrary:
    def __init__(self, skills: Sequence[Skill]) -> None:
        self._skills: dict[str, Skill] = {}
        for skill in skills:
            if skill.name in self._skills:
                raise ValueError(f"Duplicate skill name: {skill.name}")
            self._skills[skill.name] = skill
        self.toolset = FunctionToolset[Any](id="skills", max_retries=2)

        @self.toolset.tool_plain
        async def read_skill(name: str) -> str:
            """读取技能目录中的概念说明、操作方式和流程，执行相关任务前按需阅读。

            Args:
                name: 系统提示词中列出的技能名称，不接受文件路径。
            """
            skill = self._skills.get(name)
            if skill is None:
                raise ModelRetry("未知技能，请使用当前系统提示词技能目录中列出的名称。")
            return skill.content

    @property
    def instructions(self) -> str:
        if not self._skills:
            return ""
        catalog = "\n".join(
            f"- {skill.name}: {skill.description}" for skill in self._skills.values()
        )
        return "运行技能（按需调用 read_skill）：\n" + catalog


def load_builtin_skills() -> tuple[Skill, ...]:
    """Read packaged SKILL.md files explicitly at AI startup, never on import."""
    skills = []
    yaml = YAML(typ="safe")
    for directory in sorted(files(__package__).iterdir(), key=lambda item: item.name):
        resource = directory.joinpath("SKILL.md")
        if not directory.is_dir() or not resource.is_file():
            continue
        text = resource.read_text(encoding="utf-8")
        header, separator, content = text.removeprefix("---\n").partition("\n---\n")
        if not text.startswith("---\n") or not separator:
            raise ValueError(f"Skill {directory.name!r} needs YAML front matter")
        metadata = yaml.load(header)
        if not isinstance(metadata, dict):
            raise ValueError(f"Invalid metadata for skill {directory.name!r}")
        name, description = metadata.get("name"), metadata.get("description")
        if (
            not isinstance(name, str)
            or name != directory.name
            or not isinstance(description, str)
        ):
            raise ValueError(
                f"Invalid name or description for skill {directory.name!r}"
            )
        skills.append(Skill(name, description, content.strip()))
    return tuple(skills)
