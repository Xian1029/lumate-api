# Lumate × Lumate Studio V0.7 实施记录

## 范围与开关

本次仅在 `studio-integration-v07` 隔离分支增加 Lumate 端集成；Studio 源码未修改。`STUDIO_INTEGRATION_ENABLED` 默认 `false`，关闭时新路由不注册，现有学习功能继续运行。服务端需要独立配置 Studio 地址、客户端 ID/密钥、Webhook 密钥、允许的来源与回跳地址；密钥只放运行环境，不写入 Web 页面。

## 流程

1. 已登录用户选择自己的活跃学习空间、章节和知识点。Lumate 使用稳定 UUID 验证 `KnowledgeNode.content_node_id`，可选学习任务还要核验计划归属、课程与章节。
2. Lumate 服务端以 Studio 客户端身份查询管理员已确认映射的已发布课件。用户点击后，Lumate 向 Studio 请求 90 秒一次性启动码，同时保存 `StudioLaunch`。Studio 负责一次性兑换码、关联外部身份并创建学习会话。Lumate 管理员身份不会转换成 Studio 管理员身份。
3. Studio 完成学习后发送签名事件。Lumate 校验原始请求体、时间窗、客户端、启动记录、用户、课程、章节、知识点、资源和版本，持久保存证据。满足现有 `LEARN` 任务规则时调用原有任务服务；其余记录为 `recorded_only` 或 `pending_review`。从未直接写入 `concept_mastery`。
4. 学习空间显示可用课件、最近一次真实结果及 Studio 详细报告链接（链接依赖浏览器仍有 Studio 会话）。回跳页按启动 ID 查询已接收结果。

## 数据与兼容

新增 `studio_launches`、`studio_learning_results` 两表，原用户、学习空间、任务与进度表均未删除或重构。结果表以 `(client_id,event_id)` 和 `(client_id,studio_session_id)` 两个唯一约束保障幂等。`learning_task_id` 不设外键，以便任务删除后仍保留原始关联供人工核对。迁移文件为 `0037_studio_integration`；应用当前只支持 SQLite，日常启动通过 `create_all()` 建表，带版本记录的旧库副本可设置 `ALEMBIC_FORCE_SQLITE=1` 验证该迁移。

## 验收边界

本地真实 Lumate 登录、Studio 一次性进入、分数比较两项规则任务、预设教学提示、签名回传、回跳、任务状态与掌握度隔离均已验证。完整回归仍有 6 项前置基线失败；Studio 未提供可供 Lumate 查询未完成会话与学习时长的接口，因此学习空间“继续未完成会话”和精确耗时展示未完成。联调通过不等于 V0.7 全项验收通过。详见 `STUDIO_INTEGRATION_TEST.md`。
