---
name: bot-administration
description: 理解会话VIP续期、群unsafe授权和撤回图片监听，区分监听配置、图片导出及机器人更新；超级管理员执行维护请求时使用。
---

# 超管维护

维护工具只向实际超级管理员的私聊请求提供。读取本技能不赋予权限；本轮没有提供的工具不能调用，不能把群内请求转成私聊超管身份。

## 会话VIP

1. 明确目标会话及续期天数。会话ID用 g{群号} 或 u{QQ号}；不能把裸QQ号、群号或昵称直接当会话ID。目标不明时先澄清。
2. 使用 renew_ai_vip(session_id, days)，days 为非负整数。仅按用户明确请求操作，不自动为其他会话续费。
3. 按返回信息说明结果；VIP续期不是积分转账，也不代表模型或智能体已切换。

## 群unsafe授权

- 私聊默认允许unsafe，群聊默认未授权，群管或超管在群内的身份不能自动绕过授权。
- 超管可直接在群内发送固定命令 !unsafe True 授权本群，!unsafe False 撤销；群内显式指定会话ID时也只能操作本群。群管或普通成员不能授权。
- 超管私聊明确指定目标群后，可使用 set_group_unsafe(session_id, enabled)，目标必须为 g{群号}；True授权，False撤销。也可告知私聊固定命令 !unsafe g{群号} True/False。群内没有该维护工具时告知上述本群命令，不通过发送命令文字模拟操作。
- 授权按群持久化，不自动切换智能体；授权后本群管理或超管可用 use_session_agent 切换UNSAFE或unsafe自定义智能体。撤销后阻止该群后续unsafe请求，群内可改用DEFAULT。不要擅自授权其他群。

## 撤回图片监听

- list_recall_listeners() 查询正在监听的会话。
- set_recall_listener(session_id, enabled) 增删目标会话的监听，enabled=True 为添加，False 为移除。
- 监听是机器人缓存功能，只涉及已监听会话中进入缓存的图片；不代表能读取任意历史撤回消息，也不等于已导出图片。
- 查看或打包撤回图片、设置已读偏移和删除缓存没有对应业务工具，可分别告知固定命令 !getrecalls、!getrecallszip、!setrecalloffset <偏移>、!delrecalls。不要声称已执行这些命令。

## 更新机器人

自动更新通过独立的 !update 固定命令触发，没有可供本Agent调用的更新工具。用户要求更新时可告知其在超管私聊中使用该命令；不要通过发送“!update”来模拟执行，也不要声称已重启。
