# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Native output tool for ending an accidental activation without a reply."""

from dataclasses import dataclass

from pydantic_ai import ToolOutput


@dataclass(frozen=True)
class Aborted:
    pass


def abort() -> Aborted:
    """当消息是误唤醒、并非对你的请求且无需你参与时，静默结束本轮。

    先判断是否需要回应，再输出正文或调用有副作用的业务工具。调用本工具后不发送
    任何文字，不解释、不道歉、不确认，也不继续调用模型。
    """
    return Aborted()


abort_output = ToolOutput(abort, name="abort")
