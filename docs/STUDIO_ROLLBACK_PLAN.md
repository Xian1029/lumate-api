# Studio 集成回退与备份

## 部署前

备份数据库和应用版本，记录迁移版本。生产不得用测试环境密钥或数据库。当前应用限定 SQLite，先复制数据库文件并在副本检查新表与旧数据数量。常规启动通过 `create_all()` 新建两表；迁移文件 `0037_studio_integration` 供从版本 0036 的正式迁移校验使用，执行时需显式设置 `ALEMBIC_FORCE_SQLITE=1`。

## 应用回退

先将 `STUDIO_INTEGRATION_ENABLED=false` 并重启 Lumate API/Web，暂停 Studio 客户端投递或让 Studio 保留失败队列；旧功能可继续使用。不要因回退应用而删除 `studio_launches` 或 `studio_learning_results`，它们是审计和重试依据。检查投递队列、结果数、任务状态后再决定是否重新开启。

## 数据回退

测试数据库可从迁移前备份整体恢复。若确需正式降级，先导出两张新表及 Studio 投递队列，并确认所有事件处理完毕；再执行 `alembic downgrade 0036_per_user_ai_mode`。此操作会删除新表，必须在批准的维护窗口进行，绝不能直接清空用户、学习空间、任务或进度数据。若旧任务已被合法完成，降级不自动逆转其业务状态；需按审计记录人工复核。

隔离测试备份位于 `/private/tmp/lumate-v07-backup-20261120/`，迁移副本位于 `/private/tmp/lumate-v07-migration-check.before.db`。这些临时文件不会被提交，也不含真实学生数据。
