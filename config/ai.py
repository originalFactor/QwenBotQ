# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"大模型配置模型"

from typing import Annotated, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
)

ToolName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_:-]*$")]


class AgentLike(BaseModel):
    prompt: str
    temperature: float = 1.0
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0
    max_tokens: int | None = None
    thinking: bool = False
    unsafe: bool = False
    use_send_tool: bool = True
    register_tools: StrictBool = Field(
        default=True,
        validation_alias=AliasChoices("register_tools", "prompt_injection"),
    )
    tool_overrides: dict[ToolName, StrictBool] = Field(default_factory=dict)

    @field_validator("register_tools", mode="before")
    @classmethod
    def legacy_tool_registration(cls, value):
        if value in ("before", "after"):
            return True
        if value == "none":
            return False
        return value

    @property
    def send_tool_enabled(self) -> bool:
        return (
            self.register_tools
            and self.use_send_tool
            and self.tool_overrides.get("send", True)
        )


class LLMApiConfig(BaseModel):
    "LLM API"

    base: str
    token: str
    provider: Literal["openai", "deepseek"] = "openai"


class LLMModelConfig(BaseModel):
    "LLM Model"

    api_id: str
    model_id: str
    name: str = "Unknown"
    context_length: int | None = None
    max_tokens: int | None = None
    detail: str = ""
    support_images: bool = False  # 是否支持图片输入（可从 models.dev 自动补全）
    protocol: Literal["chat", "responses"] = "chat"
    server_tools: list[Literal["deepseek_web_search", "deepseek_read_url"]] = Field(
        default_factory=list
    )


class BoChaAPIConfig(BaseModel):
    "博查API配置"

    endpoint: str = "https://api.bocha.cn/v1/web-search"
    token: str


class DeepSeekToolsConfig(BaseModel):
    "DeepSeek 风格的独立 Search / Fetch API，与对话模型分开配置"

    token: str
    base: str = "https://api.deepseek.com/v1"
    search_enabled: bool = True
    fetch_enabled: bool = True


class LLMToolsConfig(BaseModel):
    "LLM Tools"

    bocha: BoChaAPIConfig | None = None
    deepseek: DeepSeekToolsConfig | None = None


class DefaultPromptsConfig(BaseModel):
    "默认提示词配置"

    default: AgentLike = AgentLike(
        prompt="你是我的人工智能助手，请根据我的要求提供帮助。"
    )
    unsafe: AgentLike | None = None


class ModelsDevConfig(BaseModel):
    "models.dev 自动补全配置"

    enable: bool = True  # 是否启用自动补全
    url: str = "https://models.dev/models.json"  # 数据源地址
    cache_path: str = "downloads/models_dev.json"  # 本地缓存路径
    refresh_days: int = 7  # 缓存有效期（天）


class HarnessConfig(BaseModel):
    "单轮执行预算（含工具往返与摘要）"

    max_requests: int = Field(default=12, ge=1)
    max_tool_calls: int = Field(default=24, ge=0)
    timeout_seconds: float = Field(default=120, gt=0)
    tool_timeout_seconds: float = Field(default=30, gt=0)


class LLMConfig(BaseModel):
    "大模型配置"

    apis: dict[str, LLMApiConfig]
    models: dict[str, LLMModelConfig]
    default_prompts: DefaultPromptsConfig = DefaultPromptsConfig()
    tools: LLMToolsConfig = LLMToolsConfig()
    harness: HarnessConfig = Field(default_factory=HarnessConfig)
    summarize_threshold: float = Field(default=0.8, gt=0, le=1)
    context_retention_days: int = Field(default=30, ge=1)
    models_dev: ModelsDevConfig = ModelsDevConfig()  # models.dev 自动补全
