# Lumate × Studio V0.7 本地验收记录

日期：2026-11-20。范围：隔离分支 `studio-integration-v07`、虚构学习者和独立本地数据库；未访问线上 Lumate、线上数据库或真实学生数据。Studio 源码未修改，使用独立 Docker Compose 项目 `lumate-studio-v07`。Lumate API 端口 8002、Web 端口 3004、Studio 端口 4321。浏览器回跳使用仅监听本机回环地址的临时 HTTPS 代理；Studio Webhook 经隔离 Docker 网络中的 HTTPS 网关发送。所有测试凭证保存在 `/private/tmp`，不提交。

## 真实双系统浏览器流程

使用本机 Chrome + Playwright，虚构学生 `v07_student` 登录真实 Lumate，打开虚构分数比较学习空间和进行中的学习任务；课程页真实显示 Studio 管理员确认映射的“分数大小比较”课件。点击“开始互动学习”后，Studio 90 秒单次启动码自动兑换，页面显示外部学习者为学生且不要求二次输入密码。点击预设教学提示，完成异分母与同分母两次正确预测，Studio 报告显示 2/2 规则任务；点击返回，Lumate 页面显示“已完成互动任务”“已完成规则任务：2 项”。截图：`test-artifacts/studio-v07/course-entry.png`、`studio-completed.png`、`lumate-return.png`。

数据库核验：Studio 2 条事件均为 `delivered`（第一条是只完成 1/2 规则任务的探索）；Lumate 有 `submitted|recorded_only` 和 `completed|task_completed` 各 1 条。关联任务状态 `COMPLETED` 且有完成时间；`concept_mastery` 仍为 0 条。首次“只完成一项规则”未完成计划任务。返回页展示来源于实际签名事件，不是 Mock。

## 故障与恢复

短暂停止 Studio Web：Lumate 课件查询返回 503，原课程页仍返回 200；恢复 Studio 后查询重新返回 200 且找到 1 个课件。另创建一条真实未关联计划的 Studio 会话，完成学习前停止 Lumate API：Studio 投递队列记录 `failed`、`http_502` 且保留事件；重启 API 后第 5 次自动投递成功，Lumate 仅新增 1 条 `submitted|recorded_only` 结果。先前已完成的任务及掌握度未被重算。

## 迁移与安全

- 新建 SQLite 测试库通过应用 `Base.metadata.create_all()` 建出 49 张表，含两张 Studio 表。现有测试库保留 1 个虚构用户，备份后通过 `ALEMBIC_FORCE_SQLITE=1` 从 `0036_per_user_ai_mode` 升级到 `0037_studio_integration`，再次升级无变化，用户仍为 1。备份为 `/private/tmp/lumate-v07-migration-check.before.db`。
- 旧版从空 SQLite 数据库逐条执行所有历史 Alembic 迁移会在旧 `0003` 的 PostgreSQL JSONB 语句失败；这是既有迁移限制，本地 SQLite 的正式初始化路径是 `create_all()`。另尝试隔离 PostgreSQL 空库时，Lumate 配置层明确拒绝非 SQLite URL；当前产品的正式初始化路径仍是 SQLite `create_all()`，不能声称历史 Alembic 全链通过。
- 真实 Studio 事件重发：200 / `duplicate=true`；错误签名 401；过期时间戳 401；有效签名但用户 ID 不符 422；同事件 ID 改内容 409。安全探针前后 Lumate 结果数不变。
- 另一虚构学生能登录，但查询他人课件、结果和启动均为 404；停用账号登录为 403。外部学习者进入 Studio 后 `/api/auth/me` 显示 `student`，请求 Studio 管理端返回 403。并发重复写入在真实 SQLite 文件事务测试中为一次写入、一条重复响应。

## 回归命令与结果

- `PYTHONPATH=/private/tmp/lumate-v07-testdeps:. python -m pytest -c /dev/null -q tests/test_studio_integration.py tests/test_studio_result_receiver.py`：5 通过。
- 同一环境运行 `pytest -c /dev/null -q tests`：120 通过、6 失败。六项失败在未修改的原始 Lumate 工作树中复现，分别为学习行动文案/深链 3 项、计划再生成 2 项、PPTX 章节提取 1 项；不是本分支新增的集成回归，但按本阶段全量回归要求仍属阻断项。不得报告“全量通过”。
- Studio `npm test -- --run`：14 通过。浏览器另验证资源社区列出 3 件已发布课件；杠杆课件规则预测正确并生成报告，太阳系课件规则答案正确并生成报告，均无致命脚本错误。
- Lumate Web `npm run build`：生产构建和 TypeScript 通过。修改文件 ESLint 无错误，现有课程页有 1 项 `setState` 警告。
- 浏览器未出现致命页面脚本错误或空白；一项原有 `goals` 请求在本地 HTTPS 代理下被浏览器拦截，未影响互动流程。生产部署仍需在统一 HTTPS 域名下复测。

## 尚未覆盖与阻断

未在浏览器逐项回归 Lumate 上传、章节测验、错题复习、AI Tutor、学习报告和 API Key 配置，Studio 杠杆、太阳系及资源社区已有上述浏览器检查，但创作、审核与会话恢复尚未逐项验收。Studio 未开放按外部任务查询未完成会话、可信耗时和重新授权旧报告的契约，Lumate 尚不能实现可靠的继续学习、精确学习时长或跨浏览器免登录查看 Studio 旧报告。实测全新浏览器直接打开 Studio 旧报告链接时只显示公开首页；Lumate 已保存的规则证据摘要仍可查看。服务停止与 API 重启的自动恢复已有上述实测；网络中断、用户会话过期和失效任务的完整浏览器故障演练仍未覆盖。因此当前不能宣称 V0.7 全项验收通过，也不具备进入部署验收的条件。
