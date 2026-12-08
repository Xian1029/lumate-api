# Studio 学习结果接收

## 契约

`POST /api/integrations/studio/v1/learning-results` 仅在集成开关开启且配置完整时注册。事件头为 `X-Studio-Event-Id`、`X-Studio-Timestamp`、`X-Studio-Signature`。签名为 `HMAC-SHA256(webhook_secret, ASCII(timestamp) + "." + 原始请求体)` 的小写十六进制摘要，使用恒定时间比较。请求体最多 65536 字节，时间窗为 ±300 秒，事件版本固定 1，未知客户端或无效结构拒绝。

## 处理与幂等

接收器先按客户端和事件 ID 查询既有记录。相同事件内容返回 `accepted=true, duplicate=true`；同 ID 改内容返回 409。新记录在数据库事务中写入，唯一约束同时保护事件 ID 与 Studio 会话 ID；并发碰撞回读已提交事件，同内容返回已处理状态。任务更新与证据写入在同一事务中，重复事件不会重复更新任务。Studio 端保留失败投递并支持重试。

事件必须匹配已经授权的启动记录，不能凭请求体里的用户 ID 决定归属。用户停用、学习空间归档、知识点失效或任务删除时，已验证事件保留为 `pending_review` 并写原因，不更新学习任务。规则任务未完成时为 `recorded_only`。接收器不根据 Studio 完成状态直接提高知识掌握度，也不累计学习时间。

## 操作与排查

先检查 Studio 的 `outbound_integration_events`、`integration_deliveries`，再检查 Lumate 的 `studio_learning_results.processing_status`。若事件在 Studio 为 `failed` 或 `dead`，修复网络或配置后在 Studio 管理端重试同一事件。重发成功应返回 `duplicate=true` 或原先失败后首次成功；不得修改事件 ID 或原始载荷。`pending_review` 需要人工按稳定 ID 核对，不做名称模糊补配。
