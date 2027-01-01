# QwenBotQ 架构与维护边界

## 设计目标与兼容约定

应用通过显式组件图组织功能，统一管理启动、关闭与故障隔离。QQ 会话 ID 和 NoneBot 子插件 ID 保持稳定，功能模块负责命令适配与对应业务行为。AI 使用 Pydantic AI 重写执行流程，并通过格式字段兼容历史会话数据。

原有结构的主要问题是依赖关系藏在导入顺序里：共享数据库模块注册驱动钩子，工具模块在导入时修改消息发送，文件服务在导入时创建资源，帮助文本在插件成功前就写入全局字符串。导入错误虽可被跳过，启动错误却可能终止整个机器人，且功能是否实际可用没有统一状态。

新的结构把这些行为放入显式组件图和统一生命周期；功能模块只向所属组件注册启动和清理回调。

## 代码分层

| 位置 | 职责 |
| --- | --- |
| `bot.py` | NoneBot 初始化、OneBot 适配器、Windows 事件循环策略；依次加载独立更新插件与主插件 |
| `qwenbotq/__init__.py` | NoneBot 主插件入口；仅在加载器注入 `__plugin__` 时执行启动组合 |
| `qwenbotq/bootstrap.py` | 加载模块、接入 NoneBot 生命周期、注册命令就绪检查、报告降级状态 |
| `qwenbotq/features.py` | 组件列表、显式依赖、可选功能开关及稳定顺序 |
| `qwenbotq/application.py` | 进程内唯一的 runtime、帮助注册表与不依赖渲染器的 Help 接口 |
| `qwenbotq/settings.py` | 主应用共享的一份经过校验的配置快照 |
| `qwenbotq/core/` | 仅依赖标准库的生命周期引擎与帮助注册表 |
| `qwenbotq/ai/` | 可独立导入的 harness/API、声明式工具、存储协议，以及 QQ／配置／Mongo 适配 |
| `qwenbotq/services/` | 固定命令和 harness 共用的业务服务、授权校验与类型化协议 |
| `qwenbotq/database/` | 持久化文档与数据库辅助函数；core 服务管理连接与显式文档注册 |
| 现有功能模块 | 命令、事件和功能行为；通过 runtime 注册资源生命周期 |
| 根目录 `config/` | 独立配置模型与 YAML 读写，供主应用及独立更新插件共享 |
| 根目录 `autoupdate.py` | 独立检查更新、提醒、确认拉取及重启；不依赖主应用 |

普通导入 `qwenbotq.core` 不初始化 NoneBot、不读取配置、不修改 SSL，也不创建运行目录。机器人启动时仍须先通过 NoneBot 加载主插件；不要在加载前从其他插件提前普通导入入口或功能模块。离线测试与 NoneBot 加载测试使用不同进程，避免框架插件注册状态相互污染。

## 组件依赖

箭头表示依赖方使用被指向的组件。

```mermaid
flowchart TD
    binding --> database
    binding --> alconna
    binding --> messaging
    usersystem --> database
    usersystem --> alconna
    usersystem --> messaging
    imagesearch --> database
    imagesearch --> fileserver
    imagesearch --> alconna
    imagesearch --> messaging
    imagecache --> database
    imagecache --> fileserver
    imagecache --> scheduler
    imagecache --> messaging
    ai --> database
    ai --> alconna
    ai --> messaging
    bilinotice --> database
    bilinotice --> scheduler
    superuser --> alconna
    superuser --> messaging
    help --> messaging
    lognotice
```

`lognotice` 最先启动、最后关闭。帮助与群管理不依赖数据库。AI 和 B 站订阅分别由 `ai`、`focus` 配置段启用。第三方命令解析器、调度器是组件图中的显式依赖。

## 生命周期与状态

1. 校验图中组件名的唯一性、依赖是否存在以及是否有环；声明顺序保持稳定，依赖优先。
2. 按图加载组件。禁用组件不导入；加载失败的组件记为 `failed`，其传递依赖者记为 `blocked`，其他组件继续加载。
3. 驱动启动时，由唯一的桥接钩子按依赖顺序执行应用启动回调。只有回调全部成功、依赖也已就绪的组件才进入 `ready`。
4. 启动失败后，立即逆序执行该组件的清理回调，释放已分配的一部分资源，再阻塞依赖它的功能。
5. 正常关闭时，组件先退出就绪状态，再按依赖逆序释放资源。某个清理回调报错后，继续清理剩余资源。重复 start/stop 不重复执行已完成的工作；关闭后不支持复用同一 runtime 重启。
6. 启动被取消时，清理当前组件和此前已就绪的组件，并继续传播取消异常。

| 状态 | 含义 |
| --- | --- |
| `pending` | 启用但尚未加载 |
| `disabled` | 按配置关闭，不导入 |
| `loaded` | 导入成功，尚未完成启动 |
| `ready` | 可接收事件并出现在帮助菜单中 |
| `failed` | 自身加载或启动失败，记录原因 |
| `blocked` | 必要依赖不可用，记录依赖名 |
| `stopped` | 曾就绪，现已停止接收事件并执行清理 |

`runtime.snapshot()` 返回状态快照。启动日志会列出失败和被阻塞的组件；修复后需要重启，当前不提供热重载或运行中重试。

NoneBot 的运行前置处理器按 matcher 的插件 ID 检查组件状态，覆盖没有使用用户系统依赖注入的命令、消息和通知处理器。功能加载前就建立 ID 映射，使失败导入可能遗留的 matcher 同样受到限制。帮助条目通过 ContextVar 记住所属组件，只渲染就绪组件的条目；超管内容仍仅在超管私聊中展示。

## 资源所有权

| 资源 | 所有者与清理方式 |
| --- | --- |
| Motor 客户端与 Beanie 初始化 | `database`；显式 `DOCUMENT_MODELS`，只注册本项目模型；关闭后清空客户端引用 |
| aiohttp 文件服务 runner/site | `fileserver`；启动时分配，启动失败与正常关闭都执行 cleanup |
| OneBot 发送适配 | `messaging`；启动时安装，关闭时恢复先前处理器；共享工具导入不修改适配器 |
| 日志转发 sink、队列和发送任务 | `lognotice`；跨线程日志调度到事件循环内去重，关闭移除 sink 并取消、等待任务 |
| 图片缓存目录 | `imagecache` 启动时创建；缓存过期清理与原规则一致 |
| 图片清理、B 站定时任务 | 对应功能；稳定任务 ID，关闭时移除 |
| AI harness 和共享 HTTP 客户端 | `ai`；启动时创建并绑定；关闭先解绑、取消／等待活动请求，再释放客户端并清空引用 |

文件存放位置、对外地址、端口默认值与静态目录暴露范围沿用既有配置。原有数据库文档名不变；AI 会话新增 `message_format` 与 `expires_at` 字段及 TTL 索引。启动维护会删除此前的 `SessionMessage` 消息归档集合。空 Cookies 及 Cookie 字符串末尾的分号可以正常处理。

## AI harness 与内部业务工具

```mermaid
flowchart LR
    QQ[QQ 命令与权限] --> API[RunRequest / RunResult / HarnessEvent]
    API --> Harness[AgentHarness：锁、预算、提交、摘要]
    Harness --> Graph[Pydantic AI Agent.iter]
    Graph --> Model[注入的 Model]
    Graph --> Tools[FunctionToolset 声明式工具]
    Tools --> Deps[RunContext.deps 业务服务]
    QQ --> Deps
    Deps --> Features[积分、绑定、搜图、群管理等业务]
    Graph --> Abort[abort 终止工具：静默退出]
    Harness --> Store[ConversationStore]
    Store --> Mongo[Mongo 适配器或内存实现]
```

`qwenbotq.ai` 普通导入仅暴露接口；NoneBot 加载器注入 `__plugin__` 时才导入 `ai/plugin.py` 注册命令。`ai/integration.py` 是组合根，读取配置，构造兼容 API 模型、博查服务和 Mongo store；资源都在生命周期内分配。`get_harness()` 是运行实例的依赖提供者。内部 API、原生依赖注入、工具扩展与事件语义详见 [docs/AI_API.md](docs/AI_API.md)。

Harness 显式迭代模型请求节点和工具节点，Pydantic AI 负责 schema、参数校验、工具执行和重试反馈。应用负责同会话串行、清空屏障、跨会话并发、请求／工具预算、单工具超时、整轮 deadline 和关闭取消。注入的 toolset 同样受单次工具超时约束。

`ai/budget.py` 通过原生 `prepare_model_request` capability 在每次请求前收紧输出上限，主对话、工具循环和摘要共用。已知窗口时为消息、当前指令和工具定义估计保留输入及封装空间，再取用户／模型输出上限与剩余量中的较小值，最少1且严格小于窗口；未知窗口保留原设置。不修改配置、元数据或共享模型状态，输出容量与请求次数预算分别处理。字符估计不等于服务端分词，过大的输入仍由原有压缩／拒绝路径和服务端校验处理。

运行技能位于 `ai/skills/<名称>/SKILL.md`，用于指导机器人模型理解插件概念和执行操作流程。组合根在 AI 启动时调用 `load_builtin_skills()` 读取 YAML 元数据与 Markdown 正文，通过 `AgentHarness(skills=...)` 注入；普通导入不读技能文件，独立 harness 默认无技能。名称和用途目录只放在 `read_skill` 工具说明中，正文通过原生 `read_skill(name)` 按需返回。工具只按已加载名称查表，不访问模型指定的文件路径；读取仍受普通工具预算和超时约束，不改变依赖注入或业务权限。仓库开发约定由 `AGENTS.md` 承担。

内部 API 用于将本插件其他业务预注册给 harness。`ai/feature_tools.py` 声明业务工具，`ai/dependencies.py` 按实际消息与组件就绪状态绑定服务。工具不模拟命令字符串、不调用 matcher；签到、转账、榜单、绑定、图库搜索和群管理命令复用 `services/`。群号、付款来源和引用消息不接受模型覆盖，管理工具按权限隐藏，服务执行时仍验证角色与引用消息来源。

`ai/context.py` 的冻结 `HarnessContext` 汇总当前调用者、会话和 `InvocationContext`，提供当前群、机器人、身份标记及触发／引用消息的快捷属性。QQ 入口每条消息调用 `harness.bind(context)`，得到不拥有资源的 `BoundAgentHarness`；其 `run` 创建原生请求并委托共享 harness，绑定不修改共享状态。入口只传消息正文，富文本 item 使用适配器的 CQ 格式；包装层通过 `get_context()` 按需提供本轮身份与消息快照，不向用户正文或系统提示词附加上下文。视觉模型的原生图片由包装层从当前／引用快照中补充并按 URL 去重；调用者原始内容不被修改。原始 `RunRequest` 通过 `harness_context` 暴露同一作用域并采用相同处理，依赖工厂据此绑定服务，并将 invocation 传入 `AgentDependencies`；工具通过 `ctx.deps.context` 读取。上下文不作为模型参数，显式参数保留操作所需的目标、内容和选项。同群历史共享而每次调用的身份独立，私聊的 `group_id` 为 None；未注入 InvocationContext 时不授予业务服务。

主对话系统指令仅使用调用者提示词。智能体、`RunRequest` 与绑定调用用 `register_tools` 控制全部工具注册，用 `tool_overrides` 映射控制每个函数／输出工具；`native:{kind}` 控制模型原生工具。未列出的工具默认开启，总开关优先；仍须满足依赖与权限限制。技能目录置于 `read_skill` 工具说明，发言协议置于 `send` 说明，get_context 提供消息快照。关闭 send 时改为正文流式发送，send 可用但本轮未发送时保留原生 ModelRetry 自动提醒。过滤按本轮副本执行，不修改共享 toolset。旧配置／记录的 prompt_injection before/after 映射为开启工具，none 映射为关闭全部工具；新字段和命令不再提供注入位置。

send 模式保留完整的必要发言协议：正文和最终回答不可见，问候／澄清／进展／结果均须实际调用 send，角色文风不改变通道，结束前须确认应告知用户的内容已发送；简短示例说明真正的工具调用与正文回复的区别。相同约束也写入 send 工具说明，基础交互不依赖模型先读取运行技能。

原生 output_validator 在本轮 send 可用且没有成功发送时拦截文本结束，第一次以 ModelRetry 注入“使用 send 回应或 abort”的提醒并继续同一图；再次遗漏抛出独立的 MissingResponseError，QQ 入口发送“模型未能正常回应，请联系开发者”。Aborted 直接通过。成功发送与已提醒标记只存在于本次 _generate 调用，依据原生工具成功结果更新，不扫描旧历史；业务操作不重跑，失败不提交本轮历史，提醒共用原请求预算和 deadline。流式模式或缺少 send 服务的独立 harness 不执行检查，也不会自动转发遗漏的正文。

`use_send_tool` 默认 True；实际发言条件为 `request.send_tool_enabled`，即 register_tools、use_send_tool 及 tool_overrides 中 send 的开关均开启。开启时，声明式 `send` 通过注入的 `MessageService` 即时发送到当前会话，可以多次调用并返回消息 ID；默认不引用，可显式指定本会话内可验证的回复目标，正文由 `ModelLogger` 记录。关闭时，QQ 使用同一有效条件将正文增量交给无 NoneBot 依赖的 `ai/delivery.py`，空行处发送完整段落，普通工具调用前及回答保存后补发尾段。`completed` 与摘要事件不会重发正文，工具结果、发送工具记录与正文仍保存在原生模型历史中。

`abort` 使用原生 ToolOutput，选择后立即终止，不再调用模型，也不保存本轮模型历史；同响应的工具（包括 `send`）通过 early 策略跳过。流式正文模式丢弃未发送的尾段，已经发送的段落、工具消息及其他业务操作不能撤销。

发送请求仅包含当前会话对应的 `user_id` 或 `group_id`，不把另一目标字段设为 null。业务参数或权限拒绝仍使用可重试的 `FeatureError`；发送接口拒绝、网络异常、不可用或回执格式错误使用独立的 `MessageDeliveryError`，不会进入模型重试循环。QQ 层记录会话及有限的返回码／错误描述后结束，不再通过发送故障通道补发失败提示。流式正文发送同样分类；发送结果未知时不自动重放。生成中失败不提交本轮历史，回答保存后尾段发送失败仍保留已提交的模型历史。

聊天消息不在本项目持久化，也不注册全量消息观察器。`services/onebot_messages.py` 通过 OneBot 读取服务端历史；适配器用触发消息和直接引用的类型化快照构造 `InvocationContext`。群聊／私聊历史使用 NapCat 兼容扩展，将触发 ID 固定传入 `message_seq`，不依赖模型执行时的最新消息，也不比较 QQ 消息 ID 的大小。返回最多100条，按服务端先后顺序截取到锚点。缺失扩展或锚点时报明确错误，不改查最新消息。消息段数组与 CQ 字符串统一走适配器的 Pydantic 验证接口；输入引用深度1，显式查询可展开0到5层。每次查看都必须证明当前会话归属，缺少来源字段时用会话历史查询匹配精确 ID。协议调查见 [ONEBOT_HISTORY.md](docs/ONEBOT_HISTORY.md)。

模型实际交互上下文由 `SessionContext` 按群聊／私聊保存，普通聊天只在请求内短暂存在。消息查询的 LRU 缓存上限128条；harness 用注入的 `release_dependencies` 在成功、abort、异常、超时及取消时释放它。`清空上下文` 直接删除模型历史文档；成功保存刷新 `expires_at`，默认闲置30天过期，由 MongoDB TTL 清理。读取时也检查过期，避免后台删除延迟导致旧历史复活。数据库启动维护删除旧消息归档及空／过期上下文，旧无期限上下文先获完整保留期。会话锁仍以单个 harness 为边界，多实例需要额外协调。

会话使用原生消息与版本标记，兼容旧 OpenAI 文本、图片、工具调用／结果，丢弃上轮系统指令并使用本轮指令。主回答完成后提交，再以共享请求预算执行无工具摘要；摘要失败保留已提交回答。工具副作用、QQ 发送与数据库写入没有跨系统事务；会话锁只覆盖单个 harness 实例，部署多个写入者时需额外协调。

## 新增功能的步骤

1. 在 `features.get_components(config)` 注册 `Component`，声明实际使用的数据库、文件服务、命令解析、调度或消息发送依赖；可选功能明确设置 `enabled`。
2. 在功能模块中从 `settings` 引入共享配置，从 `application` 引入 runtime。不要反向依赖包入口。
3. 通过 `@runtime.on_startup("功能名")` 和 `@runtime.on_shutdown("功能名")` 注册回调；导入时不创建网络客户端、runner、任务或运行目录。清理回调必须允许启动只完成了一部分。
4. 从 application 引入 Help，保持现有 append_help / append_superuser_help 调用习惯，注册表自动记录所属组件。帮助图片渲染是独立子插件；业务功能不依赖它，渲染器加载失败只影响帮助命令。
5. 新数据库文档加入 `database/core.py` 的 `DOCUMENT_MODELS`；禁止扫描全局 `Document.__subclasses__()`。
6. 配置模型仍放根目录 `config/`，示例字段放 `config.example.yml`；同步维护命令文档、README 和 AGENTS，并验证默认、启用和依赖失败路径。

不要在功能或共享数据库模块中直接注册 NoneBot 驱动生命周期钩子；应用自身只由 `bootstrap.py` 对接驱动。独立的 `autoupdate.py` 继续管理自己的生命周期。

## 验证与保留的限制

`poetry run pytest -q` 默认只收集离线 `tests/`。生命周期测试验证传递阻塞、局部失败清理、取消、逆序释放和帮助可见性；子进程测试使用真实 NoneBot 加载和驱动生命周期，模拟数据库初始化与消息发送，并使用本机随机端口验证静态文件服务。覆盖默认/完整配置、MongoDB 失败、端口占用、加载失败、调度器缺失、帮助渲染器缺失和 AI 启动失败。所有运行文件放在临时目录，不读取实际部署配置或调用外部 API。

仍保留以下边界：

- YAML 读取或整体配置校验失败、组件图定义错误仍可能使主插件无法加载。独立更新插件不受主应用失败影响。
- 第三方插件自行注册的驱动启动/关闭回调不受本 runtime 接管；共享普通模块出错仍影响其消费者。
- ready 表示应用启动成功，不是持续健康检查。启动后 MongoDB 断线、API 故障等仍由原有处理逻辑处理。
- 现有积分扣款、转账和绑定逻辑没有改成跨文档事务，本次调整不改变其资金一致性语义。
- 自动更新沿用 `os._exit(0)` 重启，无法执行正常关闭钩子；进程崩溃也不能保证优雅清理。
- EHentaiX 的联网脚本仍需要外部服务和 Cookies，不属于默认测试集合。
