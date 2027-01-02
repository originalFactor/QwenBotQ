# QwenBotQ 内部业务工具与 harness

本项目的内部 API 用于把插件业务功能预注册给 harness，让模型通过工具执行自然语言请求。工具直接调用共享业务服务；固定语法的 QQ 命令是这些服务的另一种适配入口。

## 已预注册的功能

机器人启动时组合 `default_toolset`（主动联网搜索／抓取）、`business_toolset`（插件业务）、运行技能读取工具 `read_skill` 与终止输出工具 `abort`，并按模型安装可选的服务端联网工具。有可信调用快照时提供本轮 `get_context`。每轮通过 `register_tools`、`tool_overrides`、`use_send_tool`、`prepare` 和依赖工厂选择实际可用的工具；主对话系统提示词始终只使用调用者指令。

| 功能 | 工具 | 可用范围 |
| --- | --- | --- |
| 本轮上下文 | `get_context` | 有 InvocationContext 且工具开启时可用；读取实际身份、会话、当前消息与直接引用 |
| 操作技能 | `read_skill` | 有已加载技能且工具开启时读取；目录在工具说明中，不授予业务权限 |
| 会话发言 | `send` | 工具开启且 `use_send_tool=True`；当前会话纯文本即时发送，可多次调用，可选显式引用 |
| 消息查看 | `get_message`、`get_recent_messages` | 当前会话；逐层验证引用来源，最近记录固定在触发锚点 |
| 帮助 | `get_bot_help` | 当前已就绪功能；管理帮助仅超管私聊 |
| 用户与积分 | `get_user_info`、`daily_sign_in`、`transfer_coins`、`get_coin_ranking` | 用户系统就绪；签到与扣款来源绑定实际发送者 |
| 今日绑定 | `bind_daily_partner` | 绑定功能就绪的群聊 |
| 图库搜索 | `search_galleries`、`next_gallery_page` | 搜图功能就绪；与命令共享搜索状态，ExHentai 需 Cookies |
| 群成员 | `find_group_members` | 当前群，最多返回20个匹配结果 |
| 群管理 | `mute_group_member`、`kick_group_member`、`retract_replied_message`、`review_group_request` | 本群管理员／群主或超管；执行时重新检查权限及机器人角色 |
| AI 设置 | `get_session_info`、`list_ai_models`、`change_ai_model`、`use_session_agent` | 改模型仅影响发送者；群聊切智能体限本群管理或超管，unsafe 群聊需超管授权；会话信息含 unsafe_allowed |
| 超管功能 | `renew_ai_vip`、`set_group_unsafe`、`list_recall_listeners`、`set_recall_listener` | 超管私聊；群 unsafe 授权目标仅允许群会话ID，监听工具还要求撤回图片组件就绪 |
| 联网搜索 | `web_search` | 已配置博查服务 |
| 主动网页／图片搜索 | `text_search`、`image_search` | 已配置 `ai.tools.deepseek` 且 `search_enabled=true`；支持以文搜图／以图搜图 |
| 网页阅读 | `web_fetch` | 已配置 `ai.tools.deepseek` 且 `fetch_enabled=true`；返回标题和 Markdown 正文 |
| 静默终止 | `abort` | 工具开启时注册，不消耗普通业务工具次数 |

例如“帮我签个到”“把我的20积分给 @小明”“找找这个关键词的图库”“把刚才那个人禁言十分钟”都由模型选择工具与类型化参数执行，不需要转写为命令字符串。AI 的唤醒条件与 VIP 要求仍沿用原有规则。下载上传、导出撤回图片、删除缓存和独立自动更新等操作继续使用各自命令，当前不在业务工具列表中。

## 运行技能（SKILL）

这里的 SKILL 提供给 `qwenbotq/ai` 的机器人模型，指导本插件中的概念、操作方式与流程。面向代码开发者的维护约定放在 `AGENTS.md`。

内置技能位于 `qwenbotq/ai/skills/<name>/SKILL.md`：

| 名称 | 内容 |
| --- | --- |
| `qq-context` | 用户／会话／消息ID、引用、聊天历史和交互方式 |
| `user-economy` | 积分、签到、转账、排行榜与今日老公 |
| `search` | 网页／图片搜索、网页阅读与图库搜索的区别、站点选择、会话翻页和下载边界 |
| `group-management` | 目标身份、时间单位、禁言／解禁、踢人、引用撤回和申请处理 |
| `assistant-settings` | 模型／智能体／上下文／VIP的区别、设置作用域与后续请求生效规则 |
| `bot-administration` | 会话VIP续期、撤回图片监听、导出与更新的固定命令入口 |

AI 组合根在启动时调用 `load_builtin_skills()`，读取包内文件并注入 `AgentHarness(skills=...)`。名称和用途目录置于 `read_skill` 工具说明，模型调用 `read_skill(name)` 获取匹配技能的 Markdown 正文，不向系统提示词追加目录或正文。读取工具按已加载名称精确查表，不读取任意文件；未知名称通过原生 ModelRetry 反馈。该工具在两种发言模式下均可用，可用 `register_tools=False` 或 `tool_overrides={"read_skill": False}` 关闭；读取消耗普通工具预算并受相同超时限制。技能内容不是权限凭据，不能使隐藏的工具出现。

普通导入不读取技能文件；独立 harness 默认 `skills=()`，没有技能目录或读取工具。受信任的内部调用者可显式注入内置或自定义技能：

```python
from qwenbotq.ai import Skill, load_builtin_skills

# AgentHarness(..., skills=load_builtin_skills())
# 或传入调用者维护的运行说明：
skills = [Skill(name="project-help", description="查询本项目的服务概念时使用。", content="# 服务说明\n...")]
# AgentHarness(..., skills=skills)
```

新增内置技能时添加 `<name>/SKILL.md`，YAML front matter 必须有与目录一致的 `name` 和非空 `description`，正文写概念解释、触发场景、所用工具、操作顺序和错误处理。名称使用小写字母起始、后续小写字母／数字／连字符，最长64字符。空正文、无效元数据和重复名称明确报错；技能在下次 AI 启动后重新加载。技能正文在通过工具读取后作为实际工具结果进入模型交互历史；目录属于工具说明。

## 业务服务与依赖注入

`services/contracts.py` 定义业务 protocol、类型化结果、可修正的 `FeatureError` 与不可自动重发的 `MessageDeliveryError`。`services/users.py`、`binding.py`、`galleries.py`、`group.py` 等承载共享操作。固定命令和工具复用签到、转账、榜单、绑定、图库搜索与群管理服务；工具不调用 matcher、不读取命令解析器状态、不执行任意 OneBot API。

`ai/dependencies.py` 通过 `request.harness_context` 取得实际消息中的身份与作用域，将用户、当前群、机器人及权限绑定到服务实例，并通过 `AgentDependencies.context` 提供给工具。`InvocationContext` 由 QQ 适配层构造，不在模型工具参数中；群号、付款来源和可撤回的引用消息均不能由模型任意指定。正文保留真实 @ 的 CQ 表达，引用消息发送者QQ号可通过 get_context 读取，供模型识别目标。

组件未就绪时不注入其服务，工具随之隐藏。普通成员看不到群管理工具；超管接口仅在超管私聊注入。群管理服务执行时再次查询当前群的调用者和机器人角色；申请处理从 OneBot 重新读取实际引用消息并验证本群与机器人发送者，不采信模型生成的申请 flag。业务拒绝通过 `FeatureError` 转为原生重试反馈，模型可以解释余额不足或权限问题。

业务工具（包括发送和消息查询）按顺序执行；签到、转账的付款用户还具有进程内锁，防止跨会话同时重复签到或超支。跨文档更新仍无事务，多个进程写入同一账户仍需额外协调。

## 发言与消息上下文

`AgentLike`、数据库 `Agent`、`RunRequest` 和 `BoundAgentHarness.run()` 支持 `register_tools=True` 与 `tool_overrides={}`。主对话的 instructions 完全等于调用者传入值，不注入发言协议、技能目录或消息上下文。

| 设置 | 行为 |
| --- | --- |
| `register_tools=False` | 不注册任何函数、输出或模型原生工具，正文流式回复 |
| `tool_overrides={"transfer_coins": False}` | 只禁用转账，未指定工具默认开启 |
| `tool_overrides={"abort": False, "read_skill": False}` | 分别禁用输出／技能工具 |
| `tool_overrides={"native:web_search": False}` | 只禁用模型原生 web_search，客户端同名工具仍由独立开关决定 |

总开关优先，单项 True 不会绕过总开关、依赖就绪或权限校验。工具名支持英文字母或下划线起始，后续字母、数字、下划线、冒号或连字符；允许为扩展工具预先设置名称。每轮复制开关再过滤，不修改共享 toolset。内置智能体在 `ai.default_prompts.default/unsafe` 设置；自定义智能体通过 `--register_tools True/False`、`--tool <工具名> <True|False>` 设置，每条命令修改一个工具，点路径原子更新保留其他工具开关。旧配置／数据库记录仍接受 `prompt_injection`：before/after 映射为 True，none 映射为 False；显式 register_tools 优先，配置补全不会覆盖旧选择。新序列化仅保存新字段，Python API 与命令选项已使用新名称。

send 的工具说明包含完整发言协议与问候示例；技能目录放在 read_skill 工具说明，当前身份、消息与直接引用通过零参数 get_context 按需读取。这些信息不进入系统指令。send 缺失的原生 ModelRetry 反馈继续保留，abort 被禁用时提醒不再建议调用 abort。

启用 send 模式且本轮 send 实际可用时，原生 output_validator 会检查本轮是否至少成功调用过一次 send。未发送而输出最终正文时，第一次抛出 ModelRetry，提醒模型“实际调用 send 发送回应，或者调用 abort 静默结束”；模型在同一图上继续，既有业务工具结果保留，不能重跑已经完成的操作。提醒后再次无发送地结束，抛出从 `qwenbotq.ai` 导出的 `MissingResponseError`，其文字为 `模型未能正常回应，请联系开发者`；QQ 入口只发送这条错误并结束。内部 Python 调用者可自行捕获该异常。

Aborted 不触发提醒；use_send_tool=False、register_tools=False、tool_overrides.send=False 或 send 不可用时不执行检查。成功发送标记与一次提醒标记仅存在于当前调用，旧会话中的 send 不计入本轮。发送工具的成功结果才计数，参数校验失败不会被当作已发送；真实发送异常仍立即中断且不重发。提醒共用现有模型请求预算和整轮 deadline，预算或超时提前耗尽仍按相应失败处理。再次遗漏时本轮不提交模型历史，不发 answer/completed；已经完成的工具副作用不回滚。

`RunRequest.use_send_tool` 默认 True。有效发言方式由 `request.send_tool_enabled` 返回，即 `register_tools and use_send_tool and tool_overrides.get("send", True)`；QQ 入口使用智能体的同一条件选择流式发送，避免关闭工具后正文未被发布。Python 示例：`await bound.run(text, model=model_id, tool_overrides={"abort": False})`。工具开关不改写保存的 use_send_tool，恢复后按其原设置决定发言。内部 API 调用者仍负责自己的发言事件处理器。

有效发言方式为 True 时，`send(text, reply_to=None)` 是模型向 QQ 用户回复的入口。工具执行时立即发送，无须等待整轮完成，可以在后续工具之前先发送进展，也可以分多次发送结果。默认不引用消息；指定 `reply_to` 时先验证目标在当前会话内，不自动串起回复链。发送内容作为纯文本处理，不解析模型生成的 CQ 码。工具返回 `SentMessage(message_id, reply_id)`，供模型后续引用。模型正文由适配层按响应写入日志，不会用正文补发回答。发送和消息查询与其他普通工具共用调用次数及超时预算。

发送请求只传与当前会话对应的 `user_id` 或 `group_id`，另一目标字段直接省略。消息内容／引用范围等 `FeatureError` 仍可反馈模型修正；OneBot `ActionFailed`、`NetworkError`、`ApiNotAvailable` 或无效发送回执会转为 `MessageDeliveryError`，保留异常原因并立即中断，不转换成 ModelRetry，不继续同响应的发送工具或再请求模型改写重发。该异常也从 `qwenbotq.ai` 导出。QQ 处理器记录 `AI 消息发送失败 [会话ID]`，包含 retcode、message、wording、msg 中已提供的诊断字段或网络原因，不打印完整回包；随后直接结束，不另发失败提示。超管告警转发是独立且有去重的机制，仍可能产生发送调用。网络异常或缺少有效消息ID时结果未知，不能据此认为原消息未送达。

有效发言方式为 False 时，harness 隐藏 `send`，其他工具继续按总开关、单项开关、依赖和权限提供。QQ 的 `ModelLogger` 同时调用 `ai/delivery.py` 的 `ParagraphSender`：`text_delta` 遇到空行即发送完整段落（支持 LF、CRLF 及含空格的空行），普通 `tool_call` 前补发响应尾段，最终 `answer` 在历史保存后补发最后一段。发送为纯文本，不自动引用，不解析 CQ 码；分段发送属于适配层事件回调，不计入普通工具调用次数，仍受整轮 deadline 约束。`completed`、摘要事件与最终结果不会重复发送正文。流异常、超时或取消时不补发未完成尾段。内置智能体通过 `ai.default_prompts.default/unsafe.use_send_tool` 配置，自定义智能体通过添加／修改命令的 `--use_send_tool True/False` 配置。

流式正文的 OneBot 发送异常同样转换为 `MessageDeliveryError`，停止后续分段并只记日志。若最终 `answer` 的尾段发送失败，主回答已经保存；中途失败则不提交本轮模型历史。两种情况都不会撤销此前发送的消息或其他工具操作。

用户输入仅包含消息正文，不再拼接当前消息／引用消息的 JSON 上下文。QQ 适配层使用 OneBot 的 `str(Message)` 将 @、图片、表情等富文本 item 按原顺序转换为 CQ 码，保留参数及转义；`ChatMessage.text` 和消息查询结果采用相同格式。harness 为有 InvocationContext 的调用提供 get_context，返回本轮 HarnessContext，含 session_id、user_id、invocation 消息 ID 与直接引用快照。只有工具实际读取的上下文才作为工具结果进入历史，不向系统提示词注入上下文。支持视觉的模型同时收到当前及直接引用消息的原生图片内容，按 URL 去重，不改写调用者传入的内容序列。输入不会继续追踪引用链。`get_message(message_id, depth=1)` 按 ID 查看本会话消息，`depth` 表示额外展开的引用边数，范围0到5；每层都验证范围，无法读取的引用以 `reply_unavailable` 标记，`reply_id` 仍保留。

`get_recent_messages(count=20)` 从 OneBot 服务端返回本会话最近1到100条消息，按先后顺序排列；包含触发消息，排除之后到达的消息以及本轮新发的回复。触发 ID 固定作为历史接口的 `message_seq`，因此排队和模型执行都不会移动锚点。QQ 消息 ID 只用于定位，不参与大小排序。群聊和私聊历史分别依赖 NapCat 兼容的 `get_group_msg_history`／`get_friend_msg_history` 扩展；服务端不支持、记录不再可用或锚点丢失时返回明确错误，不改查最新消息。返回每条消息保留引用 ID，不隐式展开引用。详见 [OneBot 协议与适配器调查](ONEBOT_HISTORY.md)。

`services/contracts.py` 中的 `MessageActions`、`MessageSource` 是可注入的 protocol；`services/messages.py` 提供发送、引用展开与参数限制，`services/onebot_messages.py` 实现服务端历史查询及会话校验。`InvocationContext.message_anchor` 是触发消息的 ChatMessage 快照，`quoted_message` 是已解析的直接引用，不属于模型参数。未传锚点的内部调用不获得消息工具。消息源优先使用本轮短缓存，未命中时调用标准 `get_msg`；若元数据不足以证明来源，再通过当前会话的历史接口匹配精确 ID。无法证明或返回跨会话结果时拒绝。临时私聊可带 group_id，仍按 message_type=private 处理。

本项目不保存普通聊天消息，不运行全量消息监听器。每轮 OneBotMessageSource 只保存最多128条的 LRU 缓存，不跨请求共享。harness 通过可选 `release_dependencies` 回调清理本轮依赖，成功、abort、异常、超时和取消均执行；机器人组合层关闭消息服务以清空缓存。OneBot 服务端的记录及消息 ID 映射由服务端维护，重启后旧 ID 可能失效，本项目不清理其记录。仅模型实际交互上下文（含本轮实际用到的工具结果）继续保存在 MongoDB。

## 静默 abort

`abort` 是声明式 `ToolOutput`，按工具开关注册：调用后直接得到 `Aborted` 结果，`end_strategy=early` 会跳过同一响应中的其他业务工具，也不再发起模型请求。harness 返回 `RunResult(aborted=True, output="")`，保留原历史，不保存本次误唤醒输入、输出或工具记录。判断时机和静默语义由工具说明提供；register_tools=False 或 tool_overrides.abort=False 时不注册该工具。

`send_tool_enabled=True` 时，QQ 适配层只把模型正文写日志，同一响应中生成的道歉或确认不会发给用户。False 时完整段落随生成即时发出，`aborted` 丢弃尚未发送的尾段；已经发送的段落无法撤销，所以 abort 的工具说明要求在输出正文或执行操作前判断是否需要回应。`aborted` 自身不发送文字、摘要提示或完成提示。已通过 `send` 发出的消息和其他业务副作用同样不能因随后 abort 而回滚；OneBot 服务端的既有消息不受本轮模型历史影响。

## Python 接口

`qwenbotq.ai` 的普通导入不会加载 NoneBot 插件、读取 `config.yml`、连接 MongoDB 或创建网络客户端。以下接口用于组合、测试与进程内部复用，没有额外 HTTP 端点。

## 绑定本轮上下文

`HarnessContext` 是每次调用的上下文快捷类。适配层从真实事件构造它，使用 `harness.bind(context)` 得到 `BoundAgentHarness`，随后只需传入问题、模型和生成选项；包装层按工具策略提供 get_context，不改写系统提示词：

```python
from qwenbotq.ai import HarnessContext, InvocationContext, get_harness

# 在可信处理器中，从真实事件提取身份；每条消息重新绑定。
context = HarnessContext(
    session_id="g777",
    user_id="123",
    invocation=InvocationContext(bot_id="100"),
)
bound = get_harness().bind(context)
result = await bound.run("帮我签到", model="configured-model-id")
```

示例中的 ID 和模型名需替换为真实处理器提供的值；QQ 入口同时注入实际权限、触发消息及引用快照。调用者只传原始正文，包装层自动处理模型可见的上下文和原生图片，无须自行拼接上下文 JSON。`bind` 不修改共享 harness、不创建客户端，也不复制会话历史。`bound.run` 委托原来的执行路径，保留锁、预算、超时、存储、事件和 `use_send_tool` 语义；它不接受用于覆盖本轮身份的 `user_id`、`group_id` 或 `session_id` 参数。同群不同用户仍共享会话历史，但每次消息必须新建上下文，不能按会话缓存某位调用者的绑定。关闭和清空操作仍由原始 harness 管理。

原来的 `harness.run(RunRequest(...))` 继续可用，`RunRequest.context` 仍是 `InvocationContext | None`。新增的 `request.harness_context` 将请求的身份与该调用快照汇总为 `HarnessContext`，供依赖工厂使用。机器人默认依赖的 `ctx.deps.context` 提供相同的快捷入口：

| 属性 | 含义 |
| --- | --- |
| `session_id`、`user_id` | 当前会话与本次实际调用者，均为字符串 |
| `group_id` | 当前群号字符串；私聊为 None |
| `bot_id` | 本次机器人ID；没有 InvocationContext 时为 None |
| `is_superuser`、`is_group_admin` | 适配层注入的身份标记；未注入时为 False |
| `message_id`、`reply_id` | 触发消息与实际直接引用的ID；可为 None |
| `message_anchor`、`quoted_message` | 本次输入和直接引用的类型化快照；可为 None |
| `invocation` | 原始 InvocationContext；独立调用可为 None |

`HarnessContext` 和绑定对象是冻结 dataclass；工具通过 Pydantic AI 原生 `RunContext` 取得它们，身份字段不会进入工具参数 schema。扩展工具应读取 `ctx.deps.context.user_id` / `.group_id`，或直接调用已经绑定当前身份的业务服务。查询本人、签到、发言、查本群排名均无需模型填写自己的QQ号或群号。工具中的 `transfer_coins.target_id`、禁言／踢人的 `user_id`、超管维护的目标 `session_id` 仍表示显式操作目标。

这是可信进程内上下文，不是权限凭据；不要从模型参数、普通正文或引用中的自述构造权限标记。不带 `InvocationContext` 的绑定不会获得机器人业务服务；服务仍检查实际权限和消息来源。自定义依赖可保存 `request.harness_context`，或在构造 `AgentDependencies` 时同时传入 `invocation=request.context`，以保留机器人、权限及消息快捷属性。

## 独立运行与依赖注入

以下示例使用离线模型，可以直接在仓库根目录通过 Poetry 执行：

```python
import asyncio
from dataclasses import dataclass

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import UsageLimits

from qwenbotq.ai import AgentHarness, HarnessContext, MemoryConversationStore, ModelSpec


@dataclass(frozen=True)
class Dependencies:
    context: HarnessContext
    project_name: str


tools = FunctionToolset[Dependencies](id="project")


@tools.tool
async def project_info(ctx: RunContext[Dependencies]) -> dict[str, str]:
    """查询当前项目及会话。"""
    return {
        "project": ctx.deps.project_name,
        "session": ctx.deps.context.session_id,
        "user": ctx.deps.context.user_id,
    }


async def main() -> None:
    harness = AgentHarness(
        models={"demo": ModelSpec(TestModel(custom_output_text="查询完成"))},
        store=MemoryConversationStore(),
        deps_type=Dependencies,
        dependencies=lambda request: Dependencies(request.harness_context, "QwenBotQ"),
        toolsets=[tools],
        usage_limits=UsageLimits(request_limit=8, tool_calls_limit=4),
        timeout_seconds=60,
        tool_timeout_seconds=10,
    )
    try:
        bound = harness.bind(HarnessContext(session_id="u123", user_id="123"))
        result = await bound.run(
            "查询项目信息", model="demo", instructions="简洁回答。",
        )
        print(result.output)
        print(result.usage.requests, result.usage.tool_calls)
    finally:
        await harness.aclose()


asyncio.run(main())
```

真实模型可替换为 Pydantic AI 的 `Model` 实例。应用组合层的 `providers.build_models()` 根据 API 的 `provider`（默认 `openai`，可选 `deepseek`）和模型 `protocol`（默认 `chat`，可选 `responses`），使用对应的原生 OpenAI／DeepSeek Chat／Responses adapter，将模型 ID、API 地址与密钥映射成 `ModelSpec`。HTTP 客户端由调用者创建、注入并关闭，`harness.aclose()` 只取消和等待自己的活动任务。业务服务也通过依赖工厂注入，例如数据库查询服务或搜索服务；工具函数只使用 `ctx.deps`。

`ModelSpec` 可设置 `context_length`、`max_tokens`、`support_images` 和默认空元组的 `native_tools`。`RunRequest.model_settings` 接受原生 `ModelSettings`；请求指定的输出上限优先于模型默认值，但两者都受本次可用窗口约束。图片输入使用 `prompt=["描述图片", ImageUrl("https://example.com/a.jpg")]`，并启用模型的 `support_images`。

DeepSeek 风格服务端工具通过每个模型的 `server_tools: [deepseek_web_search, deepseek_read_url]` 配置，两种 protocol 均支持。非空列表会为该模型选择 DeepSeek 适配器，兼容 API 的 `provider` 缺省或为 `openai`（包括旧配置自动补全的值）；同一 API 下未启用工具的模型仍按 API 的 `provider` 选择适配器。组合层按 API 与实际 provider 缓存客户端，保留地址、密钥和共享 HTTP 客户端，不修改配置。工具映射为 `WebSearchTool()`／`WebFetchTool()`，由主 agent 的 `NativeTool` capabilities 按本轮工具开关安装，摘要 agent 不安装。显式配置也支持网关模型别名；官方文档指定 `deepseek-flash`，部署者须确认其他后端的实际能力。独立调用可以直接使用 `ModelSpec(DeepSeekResponsesModel(...), native_tools=(WebSearchTool(), WebFetchTool()))`。签名、`kind`、引用与服务端用量交由 SDK 的原生消息处理，经过现有 encode/decode_history 保存，不依赖 `previous_response_id`。register_tools=False 关闭本轮原生工具，也可用 tool_overrides 的 native:web_search／native:web_fetch 分别关闭。

`ai/budget.py` 的 `OutputBudget` 使用原生 `prepare_model_request` capability，在每次生成、工具结果后的继续生成以及摘要请求前计算输出上限。已知窗口时估计当前消息、指令和普通／输出工具定义的占用，再保留32个 token 的消息封装余量；最终输出上限至少1、严格小于整个窗口，且不超过显式或模型默认上限。没有指定输出上限时使用估计剩余量，没有已知窗口时维持原请求。只调整本次请求副本，不修改配置、模型元数据、调用者的 settings 或历史。元数据中 `context_length=max_tokens=163840` 可保留为能力描述，不应直接作为请求的完成预算。

该预算沿用字符估计，不能代替服务端精确分词，图片、推理内容、消息封装和已经过大的输入仍可能被上游拒绝；输入检查与历史压缩继续走原有流程。它解决输出预算直接占满整个序列窗口的问题，不保证任意大小的输入都可通过。

## 复用运行中的插件实例

机器人通过 NoneBot 加载主插件并完成 AI 组件启动后：

```python
from qwenbotq.ai import RunRequest, get_harness

async def answer_for_session(session_id: str, user_id: str, model_id: str, text: str):
    harness = get_harness()
    return await harness.run(RunRequest(
        session_id=session_id, user_id=user_id, model=model_id, prompt=text,
    ))
```

NoneBot handler 可以使用 `Annotated[AgentHarness[AgentDependencies], Depends(get_harness)]` 注入同一个实例。AI 未启用、尚未就绪或已经关闭时，`get_harness()` 抛出 `RuntimeError`。调用者不要关闭机器人拥有的实例。普通 Python 提前导入插件入口后再让 NoneBot 加载同一入口不受支持；需要机器人集成的扩展应在主插件已加载后导入接口。

这是受信任的进程内 API。QQ 适配层提供实际权限上下文，业务服务校验操作权限；直接调用的插件负责自己的身份与授权策略。`unsafe=True` 的请求由 harness 检查：`u` 开头的私聊默认允许，`g` 开头的群聊须携带可信 `InvocationContext.unsafe_allowed=True`，群管或超管身份本身不能绕过授权。QQ 入口每次从 `SessionAgent.unsafe_allowed` 读取群授权后注入，旧记录默认未授权；引擎不直接访问数据库。超管可直接在群内发送 `!unsafe True/False` 授权／撤销本群，显式指定群会话ID时也只能操作本群；也可在私聊通过 `!unsafe g{群号} True/False` 或 `set_group_unsafe(session_id, enabled)` 管理指定群。native 超管维护工具仍仅在私聊提供，群内通过固定命令授权。授权不切换智能体，撤销后后续 unsafe 请求会被拦截。`session_id` 决定历史与锁的作用域；群聊使用 `g{群号}`，私聊使用 `u{QQ号}`。`user_id` 是本次实际调用者。未提供 `InvocationContext` 的调用只注入搜索依赖，不获得机器人业务权限。

## 声明式工具

机器人默认注册搜索和业务两个 toolset，它们共用 `AgentDependencies`，其中每个业务服务都是可替换的可选 protocol。扩展可以在 AI 启动前声明无额外资源的工具：

```python
from pydantic_ai import RunContext
from qwenbotq.ai import AgentDependencies, default_toolset

@default_toolset.tool
async def current_session(ctx: RunContext[AgentDependencies]) -> str:
    """返回当前对话的会话标识。"""
    return ctx.deps.context.session_id
```

参数类型、`Annotated` / `Field` 约束、docstring 和返回模型共同声明工具接口，Pydantic AI 生成 schema、校验参数、执行调用并反馈可重试的校验错误。不要维护第二份 JSON schema、拼接流式工具参数或编写工具名分发表。

默认 `web_search` 通过 `prepare` 判断 `ctx.deps.search` 是否存在；未注入搜索服务时，该工具不出现在模型可用列表。`SearchClient` 是可替换的 async protocol，默认实现 `BochaSearchClient` 接收调用者提供的 HTTP 客户端与凭证，原有签名与返回模型保留。

DeepSeek 主动 API 使用独立的 `DeepSeekSearchClient`、`FetchClient` protocols，分别注入 `AgentDependencies.deepseek_search` 和 `.fetch`（均为新增的 keyword-only 参数，原有位置参数仍可用）。默认 `DeepSeekWebClient(http, base, token)` 同时实现两个 port，请求 `{base}/tools/search` 与 `{base}/tools/fetch`。`ai.tools.deepseek.search_enabled` 和 `.fetch_enabled` 分别决定注入哪些 port，密钥与模型接口独立；所有客户端共享 AI 启动时创建的 HTTP 客户端。独立调用可创建客户端后通过依赖工厂注入。

`text_search(query, count=10, ori_question=None, localization="", need_content=False)` 返回 `TextSearchResult`，保留标题、URL、长短摘要、可选正文、时间与排序／权威性等元数据。`image_search` 接受相同选项以及 `image: SearchImageInput | None`：仅 query 时请求 `text_to_image`，提供 image 时请求 `image_to_image`，可附加或省略 query。图片输入的 URL／纯 Base64 必须二选一，可通过 `ImageRegion` 裁剪。`ImageSearchResult` 保留图片外链与有序的图文混合 content，缺失原图／临时图链接允许为 None；不重写临时链接，也不自动下载或上传图片。`web_fetch(url)` 返回 `FetchResult(title, content)`，content 为 Markdown；只向配置的 API 发送 URL，不直接请求目标网页。

所有主动工具在 HTTP 前校验非空白 query（最长10000字符）、count（1..50）、无凭据的 HTTP(S) URL（最长8192字符）、图片来源互斥、Base64 大小（解码后32 MiB以内）及相对裁剪区域。参数错误走原生重试；HTTP 错误／畸形响应明确失败，不能伪装为空结果。主动调用受普通工具次数、单工具超时和整轮 deadline 约束；服务端内部搜索不计入客户端工具次数，服务端搜索的内部次数限制与费用由供应商负责。

需要额外依赖时，定义自己的依赖 dataclass、toolset 和 harness，如独立示例。不要为了注册工具在模块全局创建连接。`FunctionToolset` 中的无状态函数可以在会话间共享；带状态或连接的自定义 toolset 应按原生生命周期约定隔离每次运行（例如实现 `for_run`），并明确资源所有权。当前不提供运行中动态安装／卸载工具的接口。

## 事件和结果

`await harness.run(request, on_event=callback)` 在当前任务中等待每个 async 回调，支持背压和取消。`HarnessEvent` 不暴露供应商特定的 chunk；`step` 从 1 开始标识主对话的模型请求。摘要不输出文本 delta，通过维护事件报告结果。

| `kind` | 语义 |
| --- | --- |
| `model_request` | 即将消费一个模型请求节点 |
| `model_response` | 当前模型响应已完整消费，仍可能包含 abort；日志在此刷新，流式尾段等到普通工具或已接受的回答再发送 |
| `text_delta` | 当前节点的文本增量，可能是调用工具前的中间回答；QQ 在 `send_tool_enabled=False` 时按完整段落发送 |
| `reasoning_delta` | 上游模型返回的思考文本增量；Responses 仅有 `reasoning_text` 时，在思考项的原生 `PartEndEvent` 中从 `provider_details.raw_content` 补发合并文本；不含签名及其他供应商元数据，QQ 仅在 DEBUG 日志中按模型响应合并记录 |
| `tool_call` | 工具调用事件，提供名称和调用 ID，`text` 为完整 JSON 参数 |
| `native_tool_call` | 服务端原生工具调用已完整消费，提供名称、调用 ID 及 `text` 中的完整 JSON 参数；不计入客户端工具预算，不触发流式正文尾段发送 |
| `tool_result` | 工具结果事件，也可能是参数校验反馈；提供名称和调用 ID |
| `answer` | 最终正文已接受并保存，发生在可选摘要之前；QQ 流式模式只补发缓冲尾段，不重发完整正文 |
| `context_compacted` | 已压缩历史；可能在生成前或生成后触发 |
| `compaction_failed` | 可选的生成后摘要失败，完整回答已保存 |
| `completed` | 本轮生成及保存完成 |
| `aborted` | 误唤醒已静默终止，未保存本轮历史；不发送给用户 |

QQ 的 `ModelLogger` 将 reasoning 写为 `AI reasoning [会话ID]` DEBUG 日志，将普通及服务端原生工具调用写为 `AI tool call [会话ID] [调用ID] 工具名：参数` DEBUG 日志；原生工具名称在日志中加 `native:` 前缀。每次 `model_response` 刷新 reasoning 与正文缓冲；异常退出时也会刷新已进入日志缓冲的片段。Responses 的 `raw_content` 在思考项结束、SDK 完成合并后按原顺序读取，支持字符串及字符串列表；同一思考项已有原生 content／摘要时不重复输出。加密内容及其他元数据不作为文本，不修改原生思考项或持久化历史。正文沿用 INFO 级别，reasoning 不传给 QQ 正文发送器；历史压缩摘要不产生这些增量或工具调用日志。

```python
async def observe(event):
    if event.kind == "answer":
        print(event.text)

# result = await harness.run(request, on_event=observe)
```

`RunResult.output` 是最终模型正文，QQ 适配层不会在事件发送后再次转发它；`messages` 是本轮结束时保存的原生历史（摘要成功时为摘要历史）；`usage` 聚合本轮模型请求、工具调用和摘要的消耗；`context_tokens` 是保存历史的占用统计，摘要后为估计值；`summarized` 表示本轮是否发生了摘要。`aborted=True` 时 `output` 为空、`messages` 与占用量保留原值，不保存本轮模型历史；此前已发送的工具消息与流式段落保留在 OneBot 服务端。

事件回调抛出的异常会向调用者传播。保存之前的失败不提交本轮历史；`answer`、`completed` 和生成后维护事件发生在主回答保存之后，这些回调失败或维护期间被取消时，回答仍可能已经持久化。消息发送与存储、工具操作没有跨系统事务。

## 会话、存储与执行边界

- 同一个 harness 内，同会话串行、不同会话并行。`clear(session_id)` 与 `run()` 共用会话锁，按已排队的顺序清空，后续新请求仍可继续写入。锁仅在当前进程／实例有效，多实例共享同一会话需要另外的协调机制。
- `ConversationStore` 声明 async `load`、`save`、`clear`；读空会话返回 `Conversation()`。保存应原子替换一份完整会话。内存实现复制历史避免调用者相互污染；机器人使用 `ai/store.py` 中的 Mongo 适配器和 `database/sessioncontext.py` 的写入函数。
- 模型上下文由 `expires_at` 的 TTL 索引自动清理，成功保存按 `ai.context_retention_days`（默认30天）续期；加载时也拒绝过期历史。`clear()` 删除会话历史文档。数据库启动时删除旧 `SessionMessage` 归档与空／过期上下文，旧无期限记录先获得完整保留期；调整保留天数在会话下次成功保存时生效。
- 模型、工具、存储和回调都处于整轮 deadline 中，包括等待会话锁的时间。原生 `UsageLimits` 计入主对话和摘要；`tool_calls_limit` 约束成功执行次数，参数校验失败仍消耗模型请求预算。harness 对注入的 toolset 也执行单次工具超时上限。
- 生成成功后先保存完整回答，再尝试可选摘要。摘要失败保留完整历史。生成前若估计超窗，先尝试压缩旧历史；仍超窗则拒绝，不写入。没有 `context_length` 时，按 8192 的回退窗口触发生成后摘要。估计使用字符启发式，上游的实际 token 限制仍可能拒绝请求。
- 新请求的系统指令来自 `RunRequest.instructions`，旧指令不持久化。`history.py` 将缺少格式标记的 OpenAI 历史转为原生消息，保留图片和工具调用对应关系；遇到未知内容明确报错，不丢弃。首次成功保存才设置 `message_format=pydantic-ai`。回退旧版本前应备份或清空会话。
- `AgentRequestError` 表示请求／会话策略不满足，`UsageLimitExceeded` 表示预算耗尽，`TimeoutError` 表示 harness deadline 到期，`MessageDeliveryError` 表示发送失败或结果未知且不可自动重发；其他模型或工具异常按原生类型传播。主生成取消或失败时，不提交部分历史；已发消息及已执行工具的副作用不会回滚。不要无条件重试有副作用的工具。
- `aclose()` 拒绝新请求，取消并等待活动的 `run` / `clear`；不关闭外部注入的客户端。

## 验证

`tests/test_ai_deepseek.py` 通过原生 adapter 和内存 SSE 验证 Chat／Responses 选择、服务端工具开关、签名历史的持久化回传、深度／图片搜索的结果变体与失败状态，以及 Responses 思考参数和摘要不声明联网工具。还覆盖旧 YAML 配置的默认值补全、注释／引号保留和共享网关的按模型适配器选择。`tests/test_ai_web.py` 覆盖主动 Search／Fetch 请求、以文／以图搜图、图文混合结果、参数与响应校验、工具可见性和预算；运行时 `deepseek`／`deepseek_shared_gateway` 子进程场景还验证配置组合、主插件加载与共享客户端关闭。

`tests/test_ai_harness.py` 使用 Pydantic AI 的 `TestModel` / `FunctionModel` 验证真实图节点、工具校验、依赖注入、执行预算、会话并发、取消、摘要和历史编解码。`test_ai_tool_registration.py` 验证无系统提示词注入、逐工具开关、总开关、原生工具及旧配置兼容；`test_ai_response_guard.py` 验证无 send 时的一次重试提示。`test_ai_features.py` 验证业务调用、权限过滤及 abort；`test_ai_skills.py` 验证技能包加载、目录与正文的按需提供、原生读取工具、错误反馈及预算，`test_ai_messages.py` 验证即时发送，`test_ai_delivery.py` 验证发言模式切换、工具过滤、流式分段及 abort／失败尾段处理，`test_onebot_history.py` 验证服务端游标、会话范围、引用深度、缓存上限及退出释放，`test_data_cleanup.py` 验证旧归档清理、过期与旧记录宽限期。运行时子进程的 `service_probe.py` 与 `message_probe.py` 验证实际服务及 NoneBot 消息适配。`test_ai_provider.py` 用内存 HTTP transport 验证兼容 API 的流式协议和博查响应。运行 `poetry run pytest -q` 即可，不使用真实模型、MongoDB 或 QQ。
