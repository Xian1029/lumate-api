# Studio 结果与 Lumate 学习计划关联

启动时保存 Lumate 用户、学习空间、章节、知识点、可选任务、Studio 课件及版本的稳定 ID。Studio 把 Lumate 启动 ID 作为 `external_task_id` 回传；接收器再用它查原始授权上下文。返回结果保存 `studio_session_id`，可追溯到 Studio 报告。

只有关联任务仍属于该用户的活跃计划及当前课程，类型为 `LEARN`，状态允许转换，课件与任务的显式 `studio_asset_id` 限制（如有）相符，并且 Studio 报告 `completion_status=completed` 且包含规则评价时，才调用 Lumate 原有 `LearningTaskService.complete_task()`。只打开课件、只调整参数、未完成全部规则任务不会完成计划。已完成任务的后续独立会话只记学习证据。

这属于内容任务完成，不是知识掌握度判定。Studio 的规则结果、AI 建议分别保存在原始证据中；AI 文本不能覆盖 Lumate 的规则判题，学习时间不在两个系统中重复累加。任务删除、归属改变、已取消或计划不允许转换时记录 `pending_review` 与原因，不能转接到其他同名任务。

当前 Studio 公开契约没有按外部任务查询未完成会话的接口，也没有在结果事件中提供可信学习时长，因此 Lumate 端尚不能可靠提供“继续上次会话”和精确耗时。需由 Studio 后续补充带客户端授权的会话查询、时长字段及旧报告重新授权入口，再进行端到端验收；当前 Studio 详细报告链接仅在浏览器仍持有 Studio 会话时可用。
