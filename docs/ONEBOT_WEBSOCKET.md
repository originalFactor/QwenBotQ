# OneBot 正向 WebSocket 断连诊断

## 已确认的问题

2027-01-01，在 NoneBot 2.6.0、nonebot-adapter-onebot 2.4.6、aiohttp 3.14.5 与 SnowLuma 2.4.2-node 的组合上复现：连接成功，v11 lifecycle / heartbeat 事件正常，但约30秒后抛出以下异常，适配器随后重连：

```text
TypeError: WebSocket received unexpected frame type: 9, b''
```

`9` 是标准 WebSocket Ping 控制帧的操作码，空消息体合法。SnowLuma 会定时发送该帧检查连接。它与 OneBot JSON `meta_event/heartbeat` 是两层不同的心跳。

NoneBot OneBot v11 适配器的 `_forward_ws` 创建 `Request(..., timeout=30.0)`，没有指定 `ping_interval`。NoneBot 2.6.0 的 aiohttp 驱动因此将 `autoping` 设为 `False`，把收到的 Ping 交给只接受 TEXT / BINARY 的 `WebSocket.receive()`，触发 TypeError。适配器捕获异常、断开并重新建立连接。这个错误发生在 JSON 解析之前，不是 OneBot 事件字段校验失败。

同一服务端的 `get_version_info` 返回 `app_name=SnowLuma`、`app_version=2.4.2-node`、`protocol_version=v11`，其生命周期与心跳事件能通过当前适配器校验。无需为这个错误改用 v12。

## 部署修复

安装锁定依赖，并把生效的环境文件中的驱动改为：

```dotenv
DRIVER=~aiohttp+~websockets
```

```bash
poetry install
poetry run python bot.py
```

项目已声明 `nonebot2[websockets]`。组合驱动保留 aiohttp HTTP 能力，由后面的 websockets mixin 接管 WebSocket，处理 Ping/Pong。修改后需要重启进程；只更新 `.env.example` 不会改变已有部署。NoneBot 默认环境是 `prod`，若 `.env.prod` 定义了同名配置，应修改该文件。

跨机器部署时，`ONEBOT_WS_URLS` 填 OneBot 服务端的可达地址，`config.yml` 的 `fileserver.remote_host` 填机器人可被 OneBot 访问的地址。这两个地址方向不同。

## 验证范围

离线回归使用本地 WS 服务端发出空 Ping，确认机器人传输层回发 Pong，应用层仅接收到之后的 JSON 事件，不需要 QQ、MongoDB 或部署配置。现场验证应至少保持连接超过30秒的 Ping 周期，并跨过约90秒的无响应清理窗口，观察是否重连。

本次实测原始 aiohttp 驱动在第30.0秒触发异常；相同端点换用组合驱动后持续连接101秒，收到7个正常 JSON 帧，没有重连。随后完整机器人启动，所有启用组件均就绪。

如仍有 `Failed to parse event`，应检查对应事件的字段和 Pydantic 校验错误；如果是其他关闭码、认证失败或超时，也需按实际日志另行诊断。

## 私聊输入状态的 Pydantic 调试日志

2027-01-01 20:00:10 的远端日志另有3次 `DEBUG | Event Parser Error`，异常为 `1 validation error for NotifyEvent`，缺少 `group_id`。对应事件均为 SnowLuma 上报的私聊 `notice/notify/input_status`，携带 `user_id`、`event_type`（本次为1或2）与 `status_text`，没有群号。

适配器依次尝试 `NotifyEvent`、`NoticeEvent`、`Event`。首个模型的 `group_id` 是必填项，失败时以 DEBUG 级别记录堆栈；随后通用 `NoticeEvent` 校验成功，保留全部字段。3次堆栈后均紧接 `SUCCESS | [notice.notify.input_status]`，事件已正常进入处理流程。本次完整日志没有 `Failed to parse event`，这3次校验失败没有使 WebSocket 接收循环抛出异常。

因此，应把 `DEBUG | Event Parser Error` 与 `ERROR | Failed to parse event`、`ERROR | Error while process data ... Trying to reconnect` 分开判断。只看到 Pydantic 堆栈，不能认定整条事件解析失败或因此断连。此处无需补造 `group_id=0`、关闭 Pydantic 校验或切换 OneBot v12。离线测试使用匿名构造的输入状态事件，验证适配器保留字段且不产生 ERROR 日志。

同一份累计日志还包含266次 `ValueError: Level 'debug' does not exist`，来自配置值为小写 `debug` 时的日志过滤器。NoneBot 日志级别应填大写 `DEBUG` 或 `INFO`；这与上述 Pydantic 调试日志和 Ping 控制帧异常是独立问题。该累计日志也包含更早的数据库连接失败、WS 端口拒绝连接和积分榜异常，不能据此判断它们当前仍在发生。
