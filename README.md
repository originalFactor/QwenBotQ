# QQ 娱乐机器人

使用 NoneBot2 + OneBot v11（如 NapCatQQ / SnowLuma）驱动的娱乐型 QQ 机器人

## 功能特性

- **AI 对话**：通过 Pydantic AI 接入 OpenAI / DeepSeek 风格的 Chat Completions 与 Responses API，支持多模型、自定义提示词、声明式工具、可选服务端联网，以及主动文本／图片搜索和网页抓取。
- **unsafe 授权**：私聊默认可使用 unsafe 智能体；超管可在群内发送 `!unsafe True` 授权本群，`!unsafe False` 撤销，也可私聊发送 `!unsafe g{群号} True/False` 管理指定群。
- **自然语言操作**：harness 预注册签到、积分、转账、今日绑定、图库搜索、群管理和会话设置等内部工具，按当前权限调用；误唤醒时可静默 abort。
- **会话上下文**：按群聊／私聊把模型历史持久化到 MongoDB，接近上限时自动总结；模型可按消息 ID 查看引用，或读取以本次触发为锚点的最近聊天记录。
- **工具发言**：模型通过 `send` 工具随处理进展分次回复，正文只写日志；引用默认展开一层，消息 ID 与引用 ID 均会保留。
- **识图搜图**：图片搜索功能，可选 ExHentai 源（需 Cookies）。
- **撤回图片缓存**：对监听会话中被撤回的图片自动保存，支持超级用户检索与打包下载。
- **E-Hentai 下载**：内置 `ehentaix` 库，支持图库搜索、缩略图与整本下载。
- **娱乐功能**：积分/签到系统与绑定账号。
- **B站动态订阅**：订阅 UP 主动态并推送至指定群/用户（可选）。
- **自动更新**：独立于主插件的插件定时检查远端仓库，发现新提交后私信提醒超管，超管回复 `!update` 确认才拉取并重启（可选，配置 `autoupdate` 段后生效）。
- **超级用户管理**：私聊命令管理监听会话、撤回图、拉黑、续费等。

## 部署

### 环境要求

- Python 3.11.5 or newer (below 3.14)
- MongoDB
- NapCatQQ / SnowLuma / 其他 OneBot v11 协议驱动，设置正向 WebSocket 连接
- Git
- OpenAI Format Api Key （若启用 AI 功能）

### 安装步骤

1. 克隆项目仓库

```bash
git clone --recurse-submodules https://github.com/originalFactor/QwenBotQ.git
cd QwenBotQ
```

已有克隆可运行 `git submodule update --init --recursive` 补齐 `EHentaiX/`，再安装依赖。

2. 安装依赖

```bash
pip install poetry
poetry install
```

3. 编辑配置文件

`.env` 按需复制并填写：

```bash
cp .env.example .env
vim .env
```

默认使用 `DRIVER=~aiohttp+~websockets`：HTTP 由 aiohttp 处理，正向 WebSocket 由 websockets 处理，自动响应服务端的 Ping。`poetry install` 会安装所需的 `nonebot2[websockets]` 依赖。已有部署需同步修改实际生效的 `.env` 或 `.env.prod`；两者都有 `DRIVER` 时，默认环境 `prod` 的 `.env.prod` 优先。

`ONEBOT_WS_URLS` 指向 OneBot 服务端；机器人和 OneBot 分别部署时不能使用 `127.0.0.1`。`fileserver.remote_host` 则应填写 OneBot 能访问到的机器人地址。SnowLuma 使用 v11；若日志每隔约30秒出现 `WebSocket received unexpected frame type: 9, b''` 并重连，检查驱动配置，详见 [WebSocket 断连诊断](docs/ONEBOT_WEBSOCKET.md)。

`config.yml` 位于仓库根目录，**首次启动会自动按默认值生成，已有文件中缺失的字段也会自动补全为默认值**（不会覆盖已填写的取值），因此不复制示例也能直接运行。各字段的说明与示例见 `config.example.yml`；需要立即填写的项（MongoDB、API Key 等）可在启动生成后直接编辑 `config.yml`。

> 说明：补全使用 `ruamel.yaml` 的 round-trip 写回，只会追加缺失的键，你原有的注释、引号与排版都会保留。

旧配置中的 `lottery` 和 `blackjack` 段会被忽略，新生成的配置不再包含它们。历史数据库记录不会自动删除。

4. 运行Bot

```bash
poetry run python bot.py
```

停止进程时，首次退出信号进入正常清理流程，再次收到信号会强制取消清理。项目入口已为 NoneBot 2.6.0 加入退出兼容修复：即使 OneBot 连接清理被强制取消，也会关闭内部任务组，避免额外抛出 `Attempted to exit a cancel scope that isn't the current tasks's current cancel scope`。该修复随代码更新生效，无需修改驱动配置；排查最初为何退出时，仍需查看 `Shutting down` 之前的日志。

### 自动更新（可选）

在 `config.yml` 中填写 `autoupdate` 段后，机器人会每隔 `interval` 秒 `git fetch` 远端。若远端领先本地，会私信提醒所有超管（含领先提交数与提交摘要），超管回复 `!update` 后才会执行 `git pull --ff-only` 并重启（重启沿用当前启动命令）。同一批提交只提醒一次，不会反复骚扰；`!update` 也可随时手动触发，已是最新时只回复提示、不重启。该插件与主插件分开加载，主插件导入失败时仍能提醒并拉取修复。

注意：

- 只做快进拉取。本地有未提交改动或与远端分叉时拉取会失败，只在私聊与日志中报告，不会重启。
- 不会自动安装依赖。若远端改动涉及 `pyproject.toml`/`poetry.lock`，请手动执行 `poetry install` 后再确认更新，否则可能因缺少依赖启动失败。
- 机器人尚未连接（如刚启动）时提醒发送失败会在下个检查周期重试。
- 如需关闭，删除 `config.yml` 中的 `autoupdate` 段或设置 `enable: false`；关闭后 `!update` 会提示未启用。

私聊可直接发送 `使用智能体 UNSAFE`；群聊授权后，由群管／群主或超管切换到 `UNSAFE` 或标记了 `unsafe=True` 的自定义智能体。授权按群保存，重启后保留；撤销后阻止该群后续 unsafe 请求。授权本身不切换智能体，私聊和群聊仍默认使用 `DEFAULT`，可通过 `会话信息` 查看授权状态。

### DeepSeek 联网与主动搜索（可选）

`ai.apis.<接口>.provider` 默认 `openai`，`ai.models.<模型>.protocol` 默认 `chat`，原有配置继续使用 Chat Completions。DeepSeek 官方接口或支持相同协议的网关可选择 `provider: deepseek`；`base` 仍可自定义。为模型设置非空 `server_tools` 后，该模型会自动使用 DeepSeek 适配器，即使接口的 `provider` 缺省或已补全为 `openai` 也可加载；同一网关下未启用服务端工具的其他模型继续使用接口配置的适配器。以下内容合并进现有 `ai` 配置：

```yaml
ai:
  apis:
    deepseek_api:
      provider: deepseek
      base: https://api.deepseek.com/v1
      token: sk-your-model-key
  models:
    deepseek-online:
      api_id: deepseek_api
      model_id: deepseek-flash
      protocol: responses
      server_tools: [deepseek_web_search, deepseek_read_url]
  tools:
    deepseek:
      base: https://api.deepseek.com/v1
      token: sk-your-tools-key
      search_enabled: true
      fetch_enabled: true
```

`server_tools` 默认空列表，按模型开启服务端搜索、阅读用户链接；可只选择其中一项，`protocol: chat` 也可使用。这些步骤由模型服务端执行，签名结果随原生历史保存并在后续请求回传。官方文档指定 `deepseek-flash`，其他模型或网关别名须确认实际支持。开启智能体的 `thinking` 后，可使用服务端深度思考搜索。摘要请求不声明联网工具。

`ai.tools.deepseek` 是独立的主动 API 配置，不会自动读取模型接口密钥，也不要求对话模型来自 DeepSeek。启用后模型可调用 `text_search` 查询网页，`image_search` 以文搜图或以图搜图（URL／纯 Base64，可选裁剪区域），以及 `web_fetch` 读取网页的 Markdown 正文。可分别关闭搜索或抓取；整个配置缺省时三个工具均隐藏。文本搜索支持 `site:`、`-site:`、`lang:`、`after:`、`before:`，搜索默认返回摘要，工具可用 `need_content` 请求正文。

原有 `ai.tools.bocha` 与 `web_search` 保留，可同时配置。主动搜索／抓取计入 harness 的客户端工具次数与超时预算；服务端内部搜索次数由供应商管理，仅受本轮请求时间限制。主动 Search/Fetch API 与模型服务端工具的计费方式不同，按服务商规则计费。图片搜索返回来源和图片链接，不自动向 QQ 上传图片；临时图片链接应原样使用，可能过期。

## 开发与维护

主插件按显式依赖加载并启动各功能。某个功能导入失败、文件服务端口被占用或 MongoDB 初始化失败时，只停用该组件及其依赖功能；不依赖它们的帮助、群管理和独立自动更新仍可使用。`帮助` 图片只展示已经就绪的功能，具体失败原因和被阻塞的组件会写入启动日志。修复配置或外部服务后需重启机器人，当前不提供运行中重试。配置文件本身无法读取或整体校验失败时，主插件仍会加载失败。

架构分层、依赖图和新增功能的接入方式见 [ARCHITECTURE.md](ARCHITECTURE.md)。普通导入 `qwenbotq.core` 不会启动 NoneBot、读取配置或创建下载目录；机器人运行时仍应由 `bot.py` 通过 `load_plugin("qwenbotq")` 加载主插件，避免提前普通导入该入口。

AI 使用应用管理的 harness 显式推进模型与工具节点，统一处理请求预算、工具超时、整轮超时与同会话排队。`ai.harness` 可配置默认的 12 次模型请求、24 次成功工具调用、120 秒整轮与 30 秒工具超时。不同会话可并行；清空上下文会等待本会话正在处理的请求完成。旧 OpenAI 格式历史在成功保存下一轮时转为 Pydantic AI 格式，保留文本、图片及工具记录。

已知模型 `context_length` 时，每次模型请求（含工具调用后的继续生成和摘要）会按消息、系统提示词与工具定义的估计占用收紧输出预算，确保输出上限小于整个窗口。例如元数据的上下文与最大输出均为163840时，不会原样发送163840作为本次输出上限；较小的自定义上限继续生效。这是估算，实际 token 数以服务端为准。

插件通过共享业务服务把功能提供给 harness，模型可以直接理解“帮我签到”“给 @小明 转20积分”等请求，无需匹配固定命令语法。业务工具按组件就绪状态及调用者权限提供，当前群、付款来源和引用消息由实际消息上下文绑定。`HarnessContext` 统一承载本轮身份与消息信息，内部调用可用 `harness.bind(context)` 绑定，扩展工具通过 `ctx.deps.context` 读取；模型无需填写当前用户或群号，转账收款人、禁言对象等目标仍须明确。用户消息只保留正文，@、图片、表情等富文本按原顺序格式化为 CQ 码；包装层通过 `get_context` 工具提供本轮身份、消息 ID 和一层引用，不向用户正文或系统提示词拼入上下文。支持视觉的模型同时接收当前及引用消息的原生图片。原有固定命令仍可使用。

主对话只使用智能体自己的系统提示词，不再注入交互指引、技能目录或上下文。`register_tools` 默认 True，控制本轮全部工具注册；`tool_overrides` 按工具名细分控制，例如 `{send: false, abort: false, transfer_coins: false}`，未列出的工具默认开启，总开关关闭时不会被单项 true 覆盖。搜索、业务、`get_context`、`read_skill` 和输出工具 `abort` 均可独立关闭；模型原生工具使用 `native:web_search`、`native:web_fetch` 等名称控制。开启工具仍须满足依赖就绪及权限条件。内置智能体在 `ai.default_prompts.default/unsafe` 下配置，自定义智能体用 `--register_tools True/False` 和 `--tool 工具名 True/False` 管理。旧配置／智能体的 `prompt_injection=before/after` 兼容映射为开启工具，`none` 映射为关闭全部工具；新保存记录使用新字段。

智能体的 `use_send_tool` 默认开启：在工具总开关和单项 send 开关均开启时，通过 `send` 即时回复，可多次调用；默认不引用消息，需要引用时显式指定本会话消息 ID，模型正文只写运行日志。关闭任一 send 条件后隐藏 `send`，正文按完整段落流式发送：遇到空行发送已完成段落，工具调用前及最终回答保存后补发尾段。

`send` 工具说明要求通过真实调用发送问候、澄清、进展和最终结果，并在结束前确认应告知用户的内容已发送。角色和文风要求决定发送文本，不改变发言通道；正文、最终回答和工具调用代码示例都不会自动转发。

将 NoneBot 的 `LOG_LEVEL` 设为 `DEBUG` 后，AI 日志还会记录上游返回的 reasoning 和工具调用：reasoning 按每次模型响应合并，工具调用包含会话 ID、调用 ID、名称及完整参数，服务端原生工具以 `native:` 前缀区分。reasoning 仅进入日志，不作为 QQ 回复；模型正文继续按 `INFO` 记录。
Responses 接口仅返回 `reasoning_text` 时，也会在该次模型响应结束后记录 SDK 合并的思考文本；同一思考项已有摘要时不重复输出。接口只返回加密内容而没有文本时，不产生 reasoning 文本日志。

send 可用时，若模型本轮一次也没成功发送就尝试结束，harness 会自动提醒一次，要求实际 send 回应或 abort 静默结束。提醒后再次遗漏则停止本轮，发送 `模型未能正常回应，请联系开发者`。已完成的业务操作不重跑，历史中的发送不能替代本轮发送；正文流式模式不执行这项检查。

误唤醒时可调用终止工具 `abort`，直接结束且不写入本轮模型历史；同一响应中的普通工具会跳过，流式模式丢弃尚未发送的尾段。摘要与完成通知不自动发送。此前已发送的工具回复、流式段落及已执行的业务操作无法回滚。

OneBot 拒绝发送、网络异常或发送回执无效时，本轮会立即停止，不让模型反复改写重发，也不通过同一通道追加失败提示。日志会记录会话、接口返回码与错误描述，便于区分参数错误、连接问题和服务端拒绝；超管日志转发仍按既有去重规则运行。网络超时可能发生在消息已送达之后，因此不会自动重试。

聊天消息按需从 OneBot 服务端读取，本项目不监听并归档普通聊天。`get_message` 使用标准按 ID 查询，`get_recent_messages` 使用 NapCat 兼容的群聊／私聊历史扩展，以触发消息 ID 为锚点，最多100条。可用范围由服务端保存的记录及当前消息 ID 映射决定；服务端不支持历史扩展或锚点已失效时，工具会明确报告不可用。每轮查询缓存最多128条，正常完成、abort、异常和超时都会释放。协议与适配器调查见 [OneBot 历史消息接入](docs/ONEBOT_HISTORY.md)。

模型实际交互上下文继续按会话存 MongoDB，默认自最后一次成功保存起闲置30天后自动过期，可通过 `ai.context_retention_days` 调整。`清空上下文` 直接删除该会话的模型历史。升级启动会自动删除旧 `SessionMessage` 消息归档集合、清理空／过期上下文，并为没有过期时间的旧上下文赋予完整保留期。清理仅针对本项目配置的 MongoDB，不修改 OneBot 服务端记录。工具目录、服务接口、依赖注入和权限边界见 [docs/AI_API.md](docs/AI_API.md)。

AI 内置本插件的运行技能，涵盖会话与消息、积分与绑定、网页和图库搜索、群管理、模型与智能体设置、超管维护。技能位于 `qwenbotq/ai/skills/<名称>/SKILL.md`，供机器人模型理解概念和按流程操作；目录放在 `read_skill` 工具说明中，模型按需读取具体内容，可用工具开关独立关闭。启用 AI 后自动加载，无需额外安装；技能不会扩大调用者权限。仓库开发维护说明统一放在 `AGENTS.md`。

离线验证命令：

```bash
poetry run pytest -q
poetry run black --check bot.py autoupdate.py config qwenbotq tests
poetry run pyright
```

默认 `pytest` 只收集 `tests/`，覆盖生命周期、默认/完整配置、依赖故障隔离与资源清理，以及 AI 工具参数校验、流式事件、执行预算、并发、历史兼容和摘要。模型使用离线替身，HTTP 使用内存 transport；不需要 MongoDB、QQ 连接、真实 API Key 或 Cookies。EHentaiX 的联网集成脚本仍需显式指定路径运行。

`AGENTS.md`（根目录与 `EHentaiX/` 各有一份）是面向 AI 助手的维护说明，包含项目结构、常用命令、架构边界与约定。开发者修改代码时，应与代码同步更新 `AGENTS.md` 与 `README.md`，确保描述与实际行为一致。

## ⚖️ License Migration Notice

**Important:** This project has officially transitioned its licensing from **GPLv3** to **MIT** effective **February 10, 2026**.

### Dual-License Breakdown

- **Legacy Code:** All versions, tags, and commits submitted **prior to February 10, 2026**, remain licensed under the [GNU General Public License v3.0 (GPLv3)](https://www.gnu.org/licenses/gpl-3.0.html).
- **Current & Future Code:** All new versions, features, and commits submitted **on or after February 10, 2026**, are distributed under the [MIT License](https://mit-license.org/).

This transition is intended to provide maximum flexibility for our users and to encourage broader integration within the ecosystem.

## License

- [GPLv3 License](LICENSE-GPLv3) (Before 2026/2/11)
- [MIT License](LICENSE) (After 2026/2/11)
