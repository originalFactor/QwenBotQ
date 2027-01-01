# OneBot 历史消息接入

## 协议、适配器与实现端

OneBot v11 标准公共 API 的 `get_msg(message_id)` 返回单条消息，并不定义通用的群聊／私聊历史列表接口，也不保证所有实现都有完整的会话归属字段。标准不会为本项目规定消息保留时间或消息 ID 在服务端重启后的稳定性。

NoneBot 的 OneBot v11 适配器是协议客户端，消息存储由 OneBot 服务端管理。适配器允许通过 `bot.call_api(name, **params)` 调用扩展，不需要修改适配器或另建 HTTP 客户端。`MessageEvent.reply` 已由适配器按引用 ID 调用 `get_msg` 解析，因此默认展开直接引用无需追踪整条回复链。返回内容可能是消息段数组或 CQ 字符串，本项目通过 `TypeAdapter(Message).validate_python` 使用适配器自带转换。

NapCat 的群聊和私聊历史扩展使用相同游标约定：

| 能力 | API | 本项目传入的参数 |
| --- | --- | --- |
| 单条查看 | `get_msg` | `message_id` |
| 群聊历史 | `get_group_msg_history` | 当前 `group_id`、触发 ID 作为 `message_seq`、`count`、`reverseOrder=False` |
| 私聊历史 | `get_friend_msg_history` | 当前 `user_id`、触发 ID 作为 `message_seq`、`count`、`reverseOrder=False` |

核对的 NapCat 源码先把短消息 ID 映射到内部 ID，再调用 `getMsgsIncludeSelf`；核心 API 标明结果从旧到新。省略游标或传0会改走最新消息路径，因此本项目始终显式传入触发 ID，不用 QQ 消息 ID 的大小推断顺序。群聊／私聊历史属于扩展，其他 v11 实现只有兼容这些约定时才可使用。

本次调查参考 OneBot 标准、工作区实际安装的适配器源码，以及保留 NapCat 原始实现的固定源码快照。上游 main 已不提供完整源码，下面明确保留来源与提交，不把该快照称为最新版本：

- [OneBot v11 公共 API](https://github.com/botuniverse/onebot-11/blob/master/api/public.md)
- [NoneBot OneBot v11 适配器](https://github.com/nonebot/adapter-onebot/blob/master/nonebot/adapters/onebot/v11/bot.py)
- [NapCat 群聊历史源码快照](https://github.com/Chris95743/NapCatQQ/blob/656bde25c8964085af07f28842ed2565b4d3764d/src/onebot/action/go-cqhttp/GetGroupMsgHistory.ts)
- [NapCat 私聊历史源码快照](https://github.com/Chris95743/NapCatQQ/blob/656bde25c8964085af07f28842ed2565b4d3764d/src/onebot/action/go-cqhttp/GetFriendMsgHistory.ts)
- [NapCat 核心消息 API 源码快照](https://github.com/Chris95743/NapCatQQ/blob/656bde25c8964085af07f28842ed2565b4d3764d/src/core/apis/msg.ts)

## 查询边界与缓存

本项目不持久化普通聊天，不订阅全量消息写库。用户消息正文保留 CQ 格式的富文本，不附带上下文 JSON；包装层通过可独立关闭的 `get_context` 工具提供真实触发消息与一层引用快照，保留双方消息 ID 和引用 ID，不向系统提示词注入文字。视觉模型同时接收当前／引用快照的原生图片。`ChatMessage.text` 使用适配器的 CQ 序列化，消息查询也保留富文本顺序与参数。消息源由本轮依赖工厂创建，固定机器人与会话；模型不能更换目的地或查询其他会话。

最近消息最多100条，使用触发 ID 请求服务端列表，再按该 ID 截断，包含锚点、排除之后的行。同一秒中的多条消息也通过锚点位置区分，不按时间或 ID 大小猜测。服务端未返回锚点、重启使映射失效或不支持扩展时，工具返回明确错误，不退回无锚点的“最新消息”。

`get_msg` 的结果先校验群号／私聊双方。标准响应若缺少足够的归属字段，再以当前会话调用历史扩展并匹配精确消息 ID；仍无法证明时拒绝。私聊历史中的机器人发言可由会话查询证明收件人。临时私聊即使附带群号，也按 private 处理。

本轮 LRU 缓存最多128条，仅包含触发、直接引用、实际查询结果和本轮发送。harness 通过依赖释放回调在正常完成、abort、失败、超时和取消时清空缓存；不同请求不共享消息缓存。模型真正使用的工具结果仍属于本轮模型上下文，按原生历史保存。

## 自动清理

数据库启动后，维护函数删除旧 `SessionMessage` 归档集合，并删除空／过期的模型上下文。其他业务集合及 OneBot 服务端消息不在清理范围内。此迁移可重复执行，无需运行额外命令。

模型上下文成功保存时写入 `expires_at`，默认保留30天，由 `ai.context_retention_days` 配置。MongoDB TTL 索引使用绝对到期时间；后台删除有延迟，应用读取时也会拒绝已过期上下文。没有到期字段的旧上下文首次升级获得完整保留期；之后启动不会不断续期。修改保留天数在该会话下一次成功保存时生效，`清空上下文` 直接删除该文档。

TTL 的机制与后台删除限制参见 [MongoDB TTL 索引文档](https://www.mongodb.com/docs/manual/core/index-ttl/)。

离线测试覆盖两类历史接口、数组消息、固定锚点、同秒消息、非递增 ID、跨会话拒绝、扩展缺失、缓存上限及退出清理。测试未连接真实 OneBot 或 MongoDB；具体服务端版本的兼容性仍需部署环境验证。
