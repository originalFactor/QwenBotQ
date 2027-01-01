# QwenBotQ 内部业务工具与 harness

本项目的内部 API 用于把插件业务功能预注册给 harness，让模型通过工具执行自然语言请求。工具直接调用共享业务服务；固定语法的 QQ 命令是这些服务的另一种适配入口。

## 已预注册的功能

机器人启动时同时注册 `default_toolset`（联网搜索）、`business_toolset`（插件业务）与终止输出工具 `abort`。每轮通过 `prepare` 和依赖工厂选择实际可用的工具。

| 功能 | 工具 | 可用范围 |
| --- | --- | --- |
| 会话发言 | `send` | 当前会话；纯文本即时发送，可多次调用，可选显式引用 |
| 消息查看 | `get_message`、`get_recent_messages` | 当前会话；逐层验证引用来源，最近记录固定在触发锚点 |
| 帮助 | `get_bot_help` | 当前已就绪功能；管理帮助仅超管私聊 |
| 用户与积分 | `get_user_info`、`daily_sign_in`、`transfer_coins`、`get_coin_ranking` | 用户系统就绪；签到与扣款来源绑定实际发送者 |
| 今日绑定 | `bind_daily_partner` | 绑定功能就绪的群聊 |
| 图库搜索 | `search_galleries`、`next_gallery_page` | 搜图功能就绪；与命令共享搜索状态，ExHentai 需 Cookies |
| 群成员 | `find_group_members` | 当前群，最多返回20个匹配结果 |
| 群管理 | `mute_group_member`、`kick_group_member`、`retract_replied_message`、`review_group_request` | 本群管理员／群主或超管；执行时重新检查权限及机器人角色 |
| AI 设置 | `get_session_info`、`list_ai_models`、`change_ai_model`、`use_session_agent` | 改模型仅影响发送者；群聊切智能体限本群管理或超管，unsafe 限私聊 |
| 超管功能 | `renew_ai_vip`、`list_recall_listeners`、`set_recall_listener` | 超管私聊；监听工具还要求撤回图片组件就绪 |
| 联网搜索 | `web_search` | 已配置博查服务 |
| 静默终止 | `abort` | 每轮始终注册，不消耗普通业务工具次数 |

例如“帮我签个到”“把我的20积分给 @小明”“找找这个关键词的图库”“把刚才那个人禁言十分钟”都由模型选择工具与类型化参数执行，不需要转写为命令字符串。AI 的唤醒条件与 VIP 要求仍沿用原有规则。下载上传、导出撤回图片、删除缓存和独立自动更新等操作继续使用各自命令，当前不在业务工具列表中。

## 业务服务与依赖注入

`services/contracts.py` 定义业务 protocol、类型化结果与 `FeatureError`。`services/users.py`、`binding.py`、`galleries.py`、`group.py` 等承载共享操作。固定命令和工具复用签到、转账、榜单、绑定、图库搜索与群管理服务；工具不调用 matcher、不读取命令解析器状态、不执行任意 OneBot API。

`ai/dependencies.py` 将实际消息中的 `session_id`、`user_id`、机器人及权限绑定到服务实例。`InvocationContext` 由 QQ 适配层构造，不在模型工具参数中；群号、付款来源和可撤回的引用消息均不能由模型任意指定。真实 @ 与引用消息发送者QQ号会加入本轮输入，供模型识别目标。

组件未就绪时不注入其服务，工具随之隐藏。普通成员看不到群管理工具；超管接口仅在超管私聊注入。群管理服务执行时再次查询当前群的调用者和机器人角色；申请处理从 OneBot 重新读取实际引用消息并验证本群与机器人发送者，不采信模型生成的申请 flag。业务拒绝通过 `FeatureError` 转为原生重试反馈，模型可以解释余额不足或权限问题。

业务工具（包括发送和消息查询）按顺序执行；签到、转账的付款用户还具有进程内锁，防止跨会话同时重复签到或超支。跨文档更新仍无事务，多个进程写入同一账户仍需额外协调。

## 发言与消息上下文

`send(text, reply_to=None)` 是模型向 QQ 用户回复的入口。工具执行时立即发送，无须等待整轮完成，可以在后续工具之前先发送进展，也可以分多次发送结果。默认不引用消息；指定 `reply_to` 时先验证目标在当前会话内，不自动串起回复链。发送内容作为纯文本处理，不解析模型生成的 CQ 码。工具返回 `SentMessage(message_id, reply_id)`，供模型后续引用。模型正文由适配层按响应写入日志，`answer`、`completed`、摘要和 abort 事件均不会自动发送；如果模型没有调用 `send`，不会用正文补发回答。发送和消息查询与其他普通工具共用调用次数及超时预算。

发送请求只传与当前会话对应的 `user_id` 或 `group_id`，另一目标字段直接省略。消息内容／引用范围等 `FeatureError` 仍可反馈模型修正；OneBot `ActionFailed`、`NetworkError`、`ApiNotAvailable` 或无效发送回执会转为 `MessageDeliveryError`，保留异常原因并立即中断，不转换成 ModelRetry，不继续同响应的发送工具或再请求模型改写重发。该异常也从 `qwenbotq.ai` 导出。QQ 处理器记录 `AI 消息发送失败 [会话ID]`，包含 retcode、message、wording、msg 中已提供的诊断字段或网络原因，不打印完整回包；随后直接结束，不另发失败提示。超管告警转发是独立且有去重的机制，仍可能产生发送调用。网络异常或缺少有效消息ID时结果未知，不能据此认为原消息未送达。

输入用类型化消息记录表达当前消息及一层引用，保留 `message_id`、`sender_id`、`reply_id`、文本、真实 @ 和图片地址。支持视觉的模型同时收到当前及直接引用消息的原生图片内容。输入不会继续追踪引用链。`get_message(message_id, depth=1)` 按 ID 查看本会话消息，`depth` 表示额外展开的引用边数，范围0到5；每层都验证范围，无法读取的引用以 `reply_unavailable` 标记，`reply_id` 仍保留。

`get_recent_messages(count=20)` 从 OneBot 服务端返回本会话最近1到100条消息，按先后顺序排列；包含触发消息，排除之后到达的消息以及本轮新发的回复。触发 ID 固定作为历史接口的 `message_seq`，因此排队和模型执行都不会移动锚点。QQ 消息 ID 只用于定位，不参与大小排序。群聊和私聊历史分别依赖 NapCat 兼容的 `get_group_msg_history`／`get_friend_msg_history` 扩展；服务端不支持、记录不再可用或锚点丢失时返回明确错误，不改查最新消息。返回每条消息保留引用 ID，不隐式展开引用。详见 [OneBot 协议与适配器调查](ONEBOT_HISTORY.md)。

`services/contracts.py` 中的 `MessageActions`、`MessageSource` 是可注入的 protocol；`services/messages.py` 提供发送、引用展开与参数限制，`services/onebot_messages.py` 实现服务端历史查询及会话校验。`InvocationContext.message_anchor` 是触发消息的 ChatMessage 快照，`quoted_message` 是已解析的直接引用，不属于模型参数。未传锚点的内部调用不获得消息工具。消息源优先使用本轮短缓存，未命中时调用标准 `get_msg`；若元数据不足以证明来源，再通过当前会话的历史接口匹配精确 ID。无法证明或返回跨会话结果时拒绝。临时私聊可带 group_id，仍按 message_type=private 处理。

本项目不保存普通聊天消息，不运行全量消息监听器。每轮 OneBotMessageSource 只保存最多128条的 LRU 缓存，不跨请求共享。harness 通过可选 `release_dependencies` 回调清理本轮依赖，成功、abort、异常、超时和取消均执行；机器人组合层关闭消息服务以清空缓存。OneBot 服务端的记录及消息 ID 映射由服务端维护，重启后旧 ID 可能失效，本项目不清理其记录。仅模型实际交互上下文（含本轮实际用到的工具结果）继续保存在 MongoDB。

## 静默 abort

`abort` 是声明式 `ToolOutput`：调用后直接得到 `Aborted` 结果，`end_strategy=early` 会跳过同一响应中的其他业务工具，也不再发起模型请求。harness 返回 `RunResult(aborted=True, output="")`，保留原历史，不保存本次误唤醒输入、输出或工具记录。系统附加工具使用说明，要求先判断是否需要回应，再执行有副作用的操作。

QQ 适配层只把模型正文写日志，故同一响应中生成的道歉、确认或空段落不会泄漏给用户；`aborted` 不发送文字、摘要提示或完成提示。引擎提供内部 `text_delta` 事件供观察，观察者不应将它们发布给用户。已在前一模型步骤通过 `send` 发出的消息和其他业务副作用不能因随后 abort 而回滚；OneBot 服务端的既有消息不受本轮模型历史影响。

`ai/budget.py` 的 `OutputBudget` 使用原生 `prepare_model_request` capability，在每次生成、工具结果后的继续生成以及摘要请求前计算输出上限。已知窗口时估计当前消息、指令和普通／输出工具定义的占用，再保留32个 token 的消息封装余量；最终输出上限至少1、严格小于整个窗口，且不超过显式或模型默认上限。没有指定输出上限时使用估计剩余量，没有已知窗口时维持原请求。只调整本次请求副本，不修改配置、模型元数据、调用者的 settings 或历史。元数据中 `context_length=max_tokens=163840` 可保留为能力描述，不应直接作为请求的完成预算。

该预算沿用字符估计，不能代替服务端精确分词，图片、推理内容、消息封装和已经过大的输入仍可能被上游拒绝；输入检查与历史压缩继续走原有流程。它解决输出预算直接占满整个序列窗口的问题，不保证任意大小的输入都可通过。

## Python 接口

`qwenbotq.ai` 的普通导入不会加载 NoneBot 插件、读取 `config.yml`、连接 MongoDB 或创建网络客户端。以下接口用于组合、测试与进程内部复用，没有额外 HTTP 端点。

## 绑定本轮上下文

`HarnessContext` 是每次调用的上下文快捷类。适配层从真实事件构造它，使用 `harness.bind(context)` 得到 `BoundAgentHarness`，随后只需传入问题、模型和生成选项：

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

示例中的 ID 和模型名需替换为真实处理器提供的值；QQ 入口同时注入实际权限、触发消息及引用快照。`bind` 不修改共享 harness、不创建客户端，也不复制会话历史。`bound.run` 委托原来的执行路径，保留锁、预算、超时、存储、事件语义；它不接受用于覆盖本轮身份的 `user_id`、`group_id` 或 `session_id` 参数。同群不同用户仍共享会话历史，但每次消息必须新建上下文，不能按会话缓存某位调用者的绑定。关闭和清空操作仍由原始 harness 管理。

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

from qwenbotq.ai import AgentHarness, MemoryConversationStore, ModelSpec, RunRequest


@dataclass(frozen=True)
class Dependencies:
    session_id: str
    project_name: str


tools = FunctionToolset[Dependencies](id="project")


@tools.tool
async def project_info(ctx: RunContext[Dependencies]) -> dict[str, str]:
    """查询当前项目及会话。"""
    return {"project": ctx.deps.project_name, "session": ctx.deps.session_id}


async def main() -> None:
    harness = AgentHarness(
        models={"demo": ModelSpec(TestModel(custom_output_text="查询完成"))},
        store=MemoryConversationStore(),
        deps_type=Dependencies,
        dependencies=lambda request: Dependencies(request.session_id, "QwenBotQ"),
        toolsets=[tools],
        usage_limits=UsageLimits(request_limit=8, tool_calls_limit=4),
        timeout_seconds=60,
        tool_timeout_seconds=10,
    )
    try:
        result = await harness.run(RunRequest(
            session_id="u123", user_id="123", model="demo",
            prompt="查询项目信息", instructions="简洁回答。",
        ))
        print(result.output)
        print(result.usage.requests, result.usage.tool_calls)
    finally:
        await harness.aclose()


asyncio.run(main())
```

真实模型可替换为 Pydantic AI 的 `Model` 实例。应用组合层使用 `OpenAIChatModel` 和 `OpenAIProvider`，将配置中的模型 ID、API 地址与密钥映射成 `ModelSpec`。HTTP 客户端由调用者创建、注入并关闭，`harness.aclose()` 只取消和等待自己的活动任务。业务服务也通过依赖工厂注入，例如数据库查询服务或搜索服务；工具函数只使用 `ctx.deps`。

`ModelSpec` 可设置 `context_length`、`max_tokens` 和 `support_images`。`RunRequest.model_settings` 接受原生 `ModelSettings`；请求指定的输出上限优先于模型默认值。图片输入使用 `prompt=["描述图片", ImageUrl("https://example.com/a.jpg")]`，并启用模型的 `support_images`。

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

这是受信任的进程内 API。QQ 适配层提供实际权限上下文，业务服务校验操作权限；直接调用的插件负责自己的身份与授权策略。`unsafe=True` 的请求仍由 harness 检查，仅允许 `u` 开头的私聊会话。`session_id` 决定历史与锁的作用域；群聊使用 `g{群号}`，私聊使用 `u{QQ号}`。`user_id` 是本次实际调用者。未提供 `InvocationContext` 的调用只注入搜索依赖，不获得机器人业务权限。

## 声明式工具

机器人默认注册搜索和业务两个 toolset，它们共用 `AgentDependencies`，其中每个业务服务都是可替换的可选 protocol。扩展可以在 AI 启动前声明无额外资源的工具：

```python
from pydantic_ai import RunContext
from qwenbotq.ai import AgentDependencies, default_toolset

@default_toolset.tool
async def current_session(ctx: RunContext[AgentDependencies]) -> str:
    """返回当前对话的会话标识。"""
    return ctx.deps.session_id
```

参数类型、`Annotated` / `Field` 约束、docstring 和返回模型共同声明工具接口，Pydantic AI 生成 schema、校验参数、执行调用并反馈可重试的校验错误。不要维护第二份 JSON schema、拼接流式工具参数或编写工具名分发表。

默认 `web_search` 通过 `prepare` 判断 `ctx.deps.search` 是否存在；未注入搜索服务时，该工具不出现在模型可用列表。`SearchClient` 是可替换的 async protocol，默认实现 `BochaSearchClient` 接收调用者提供的 HTTP 客户端与凭证。

需要额外依赖时，定义自己的依赖 dataclass、toolset 和 harness，如独立示例。不要为了注册工具在模块全局创建连接。`FunctionToolset` 中的无状态函数可以在会话间共享；带状态或连接的自定义 toolset 应按原生生命周期约定隔离每次运行（例如实现 `for_run`），并明确资源所有权。当前不提供运行中动态安装／卸载工具的接口。

## 事件和结果

`await harness.run(request, on_event=callback)` 在当前任务中等待每个 async 回调，支持背压和取消。`HarnessEvent` 不暴露供应商特定的 chunk；`step` 从 1 开始标识主对话的模型请求。摘要不输出文本 delta，通过维护事件报告结果。

| `kind` | 语义 |
| --- | --- |
| `model_request` | 即将消费一个模型请求节点 |
| `model_response` | 当前模型响应已完整消费，仍可能包含 abort，不应据此向用户发消息 |
| `text_delta` | 当前节点的文本增量，可能是调用工具前的中间回答 |
| `tool_call` | 工具调用事件，提供名称和调用 ID |
| `tool_result` | 工具结果事件，也可能是参数校验反馈；提供名称和调用 ID |
| `answer` | 最终正文已接受并保存，仅供内部观察；发生在可选摘要之前，不自动向 QQ 发布 |
| `context_compacted` | 已压缩历史；可能在生成前或生成后触发 |
| `compaction_failed` | 可选的生成后摘要失败，完整回答已保存 |
| `completed` | 本轮生成及保存完成 |
| `aborted` | 误唤醒已静默终止，未保存本轮历史；不发送给用户 |

```python
async def observe(event):
    if event.kind == "answer":
        print(event.text)

# result = await harness.run(request, on_event=observe)
```

`RunResult.output` 是最终模型正文，QQ 适配层不会转发它；`messages` 是本轮结束时保存的原生历史（摘要成功时为摘要历史）；`usage` 聚合本轮模型请求、工具调用和摘要的消耗；`context_tokens` 是保存历史的占用统计，摘要后为估计值；`summarized` 表示本轮是否发生了摘要。`aborted=True` 时 `output` 为空、`messages` 与占用量保留原值，不保存本轮模型历史；此前已完成的显式发送保留在 OneBot 服务端。

事件回调抛出的异常会向调用者传播。保存之前的失败不提交本轮历史；`answer`、`completed` 和生成后维护事件发生在主回答保存之后，这些回调失败或维护期间被取消时，回答仍可能已经持久化。消息发送与存储、工具操作没有跨系统事务。

## 会话、存储与执行边界

- 同一个 harness 内，同会话串行、不同会话并行。`clear(session_id)` 与 `run()` 共用会话锁，按已排队的顺序清空，后续新请求仍可继续写入。锁仅在当前进程／实例有效，多实例共享同一会话需要另外的协调机制。
- `ConversationStore` 声明 async `load`、`save`、`clear`；读空会话返回 `Conversation()`。保存应原子替换一份完整会话。内存实现复制历史避免调用者相互污染；机器人使用 `ai/store.py` 中的 Mongo 适配器和 `database/sessioncontext.py` 的写入函数。
- 模型上下文由 `expires_at` 的 TTL 索引自动清理，成功保存按 `ai.context_retention_days`（默认30天）续期；加载时也拒绝过期历史。`clear()` 删除会话历史文档。数据库启动时删除旧 `SessionMessage` 归档与空／过期上下文，旧无期限记录先获得完整保留期；调整保留天数在会话下次成功保存时生效。
- 模型、工具、存储和回调都处于整轮 deadline 中，包括等待会话锁的时间。原生 `UsageLimits` 计入主对话和摘要；`tool_calls_limit` 约束成功执行次数，参数校验失败仍消耗模型请求预算。harness 对注入的 toolset 也执行单次工具超时上限。
- 生成成功后先保存完整回答，再尝试可选摘要。摘要失败保留完整历史。生成前若估计超窗，先尝试压缩旧历史；仍超窗则拒绝，不写入。没有 `context_length` 时，按 8192 的回退窗口触发生成后摘要。估计使用字符启发式，上游的实际 token 限制仍可能拒绝请求。
- 新请求的系统指令来自 `RunRequest.instructions`，旧指令不持久化。`history.py` 将缺少格式标记的 OpenAI 历史转为原生消息，保留图片和工具调用对应关系；遇到未知内容明确报错，不丢弃。首次成功保存才设置 `message_format=pydantic-ai`。回退旧版本前应备份或清空会话。
- `AgentRequestError` 表示请求／会话策略不满足，`UsageLimitExceeded` 表示预算耗尽，`TimeoutError` 表示 harness deadline 到期；其他模型或工具异常按原生类型传播。主生成取消或失败时，不提交部分历史；已发消息及已执行工具的副作用不会回滚。不要无条件重试有副作用的工具。
- `aclose()` 拒绝新请求，取消并等待活动的 `run` / `clear`；不关闭外部注入的客户端。

## 验证

`tests/test_ai_harness.py` 使用 Pydantic AI 的 `TestModel` / `FunctionModel` 验证真实图节点、工具校验、依赖注入、执行预算、会话并发、取消、摘要和历史编解码。`test_ai_features.py` 验证业务调用、权限过滤及 abort；`test_ai_messages.py` 验证即时发送，`test_onebot_history.py` 验证服务端游标、会话范围、引用深度、缓存上限及退出释放，`test_data_cleanup.py` 验证旧归档清理、过期与旧记录宽限期。运行时子进程的 `service_probe.py` 与 `message_probe.py` 验证实际服务及 NoneBot 消息适配。`test_ai_provider.py` 用内存 HTTP transport 验证兼容 API 的流式协议和博查响应。运行 `poetry run pytest -q` 即可，不使用真实模型、MongoDB 或 QQ。
