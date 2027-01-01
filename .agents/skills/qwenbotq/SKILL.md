---
name: qwenbotq
description: 在 QwenBotQ 仓库内开发或维护插件、Pydantic AI harness、声明式工具、配置和会话存储，或调用其内部 Python API 时使用。
---

# QwenBotQ 开发与集成

先读仓库根目录 `AGENTS.md`，按任务选择参考：架构与生命周期见 `ARCHITECTURE.md`，AI 调用、事件、存储协议和工具示例见 `docs/AI_API.md`，用户命令见 `USAGE.md`。修改配置或部署前读 `README.md`、`config.example.yml` 和 `SECURITY.md`。

## 选择修改位置

- AI 流程策略放 `qwenbotq/ai/harness.py`，模型与业务 I/O 通过构造函数注入；保持引擎可在未初始化 NoneBot 时独立导入。
- 插件业务操作放 `qwenbotq/services/`，由固定命令和 harness 共同调用；预注册工具放 `ai/feature_tools.py`，在 `ai/dependencies.py` 按组件状态、真实消息与权限注入服务，不模拟命令或调用 matcher。
- QQ 权限、单层引用转换与模型正文日志放 `ai/plugin.py`；发言服务放 `services/messages.py`，OneBot 历史读取放 `services/onebot_messages.py`；运行资源在 `ai/integration.py` 组合并通过组件生命周期创建／释放。
- 用原生 `FunctionToolset` 和带类型的函数声明工具，通过 `RunContext.deps` 调用业务服务，按需用 `prepare` 隐藏未配置的工具。现有 `tools.py` 和 `funcs/web_search.py` 是可替换服务的实例。
- 其他插件在主插件已加载、AI 已启动后调用 `get_harness().run(RunRequest(...))`，或使用 `Depends(get_harness)`。内部调用者承担自身授权，不关闭机器人拥有的 harness。独立嵌入则创建自己的模型、存储、依赖与 harness。
- 配置模型放根目录 `config/`，持久化模型／写入函数放 `qwenbotq/database/`，新增组件在 `features.py` 声明依赖。独立 `autoupdate.py` 不导入主包。

## 保持执行语义

内部 API 首先用于向 harness 提供本插件业务能力。群号、付款账户和引用消息绑定真实调用者，模型不提供这些权限字段。未就绪的组件及无权限的工具隐藏，服务仍验证实际授权。

静默 `abort` 使用原生终止输出工具，跳过同响应的所有普通工具（含 `send`），不继续模型请求，不保存本轮模型历史。QQ 模型回复只由 `send` 工具即时发送，可多次调用；正文、`answer`／`completed` 和摘要事件均不自动发送。正文只写日志，先判断误唤醒再执行发送或其他副作用。此前步骤已经发送的消息不能因 abort 或失败回滚；不要无条件重放。

模型实际交互历史继续按会话保存在 MongoDB；普通聊天消息不持久化，不注册全量消息观察器。`InvocationContext.message_anchor` 是触发消息快照，`quoted_message` 是直接引用快照。历史从 OneBot 服务端按需读取，最近记录固定将触发 ID 作为 `message_seq`，包含触发消息且排除之后的消息，最多100条。群聊／私聊历史依赖 NapCat 兼容扩展，不属于标准 v11；不支持或缺失锚点时返回明确错误，禁止改查最新记录。消息 ID 不用于排序。消息段数组／CQ字符串通过适配器的 Pydantic 验证接口转换。每轮 LRU 缓存最多128条，harness 的 `release_dependencies` 在成功、abort、异常、超时及取消时释放缓存；不得改为全局消息归档。详见 `docs/ONEBOT_HISTORY.md`。

输入默认只展开一层引用并保留消息 ID 与 reply_id，`get_message` 可显式展开0到5层，逐层验证当前会话；元数据不足时需通过会话历史查询证明精确 ID 归属。`send` 默认不引用，可显式提供当前会话消息 ID，不自动串联回复。数据库启动维护删除旧 `SessionMessage` 集合和空／过期模型历史；模型上下文以 `expires_at` 的 TTL 索引清理，默认成功保存后闲置30天过期，由 `ai.context_retention_days` 配置。旧记录先获得完整保留期；清空上下文直接删记录，不删除用户或 OneBot 服务端数据。

显式迭代 Pydantic AI 图节点；不另写 SDK 流式解析、工具 JSON schema 或工具名分发表。同会话运行和清空共享串行边界，不同会话可并行。完整回答先保存，摘要作为后续维护；生成失败不提交部分历史。旧 OpenAI 历史按格式转换，保留图片和工具调用对应关系，不静默删弃未知数据。

网络客户端和任务由创建者管理。组件关闭先取消／等待正在运行的请求，再关闭它们依赖的客户端。进程内会话锁不代表跨实例协调，工具副作用不随对话历史回滚。需要扩展这些边界时先明确实际调用方与资源所有权。

## 完成与验证

同步维护描述变化的 `README.md`、`USAGE.md`、`AGENTS.md` 和 API／架构文档，配置字段更新 `config.example.yml`。保留 MIT 头；不读取或提交真实部署密钥、Cookies、`config.yml`。抽奖和 21 点已移除。

使用 `TestModel` / `FunctionModel`、内存存储和 HTTP mock transport 验证行为，不发起真实模型调用。默认测试仅收集 `tests/`：

```bash
poetry run pytest -q
poetry run black --check bot.py autoupdate.py config qwenbotq tests
poetry run pyright
git diff --check
```

修改可选功能时同时验证禁用／默认配置和启用路径；生命周期测试的子进程及临时目录用于隔离 NoneBot 注册状态和运行数据。
