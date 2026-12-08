
## 2026-11-24 互动卡片重复与展示

章节内同一课件命中三个知识点时，content-assets现在按课件ID合并，保留knowledge_points和兼容的启动知识点ID。前端兼容旧版重复响应，类型中文化，新增紫蓝卡片、公开封面、知识点标签和醒目按钮。封面使用同源公开只读转发，无需放宽CSP。

生产Next.js和Docker构建通过。组件Vitest 3项通过；直接Python合并断言4类通过；真实两个章节均1卡片/3知识点。真实演示账号Chrome验证封面和进入学习成功；旧重复响应样例在四视口通过。Studio 54项单元通过。完整pytest未执行（运行容器无pytest），未宣称全量后台测试通过。证据保存在lumate-studio/test-artifacts/lumate-resource-cards/，区分真实演示和网络层兼容样例，无用户数据删除或覆写。

## 2026-11-24 返回章节与后台同步

返回页不再阻塞等待结果，改为恢复`/course/:id?node=:chapter&studio_launch=:launch`；启动时保存返回上下文，无本地上下文时通过当前用户限定接口恢复。章节内后台查询本次启动结果，保留超时/错误提示和刷新入口。旧`/unit/`错误路由已移除。结果列表支持launch_id精确过滤，仍按用户/课程限权。

生产Next.js构建及Docker健康，相关Vitest5项通过。Studio真实端到端脚本`tests/e2e-return-flow.mjs`验证完整操作、结果暂不可见时先回原章节、后台刷新、丢失存储后恢复及未知启动404。本次本地返回136ms、投递61ms（一次），不作为一般网络保证。未运行完整pytest，证据位于Studio的test-artifacts/return-flow/。

## 2026-11-24 知识图谱只读学习证据

用户调整范围后，图谱不再嵌入互动课件/练习入口，改为已有学习结果：提交/规则任务完成、已验证任务数、时间、反馈链接；最近两条展示，较早结果折叠。结果接口新增知识点精确过滤，保持用户与课程隔离。面板独立于SVG滚动画布，限制宽高并支持内部滚动及关闭。

相关Vitest12项通过、Next.js及Docker构建健康。Chrome使用真实演示记录检查1000/420/280/240px面板，无资源或启动请求、无练习按钮，记录可读、关闭正常，无页面异常。演示正文太短会跳去原文页，因此测试仅在浏览器响应中扩展其长度以呈现GraphView，不改数据库；学习结果使用真实持久化记录。证据在Studio的test-artifacts/graph-evidence/。

## 2026-11-24 区分未结束和未送达

真实排查发现三项规则任务正确但未提交结束，故无可投递结果。“保存并返回”先调用Studio既有完成接口，再回章节；失败留页重试。新增所有者限定launch-status只读端点，未结束时显示返回提交入口，不再误报长期同步。保留该章节以前收到的学习结果，避免空的新会话遮住历史。

已有完整评价证据的一条旧记录经定向补提交已送达，两端数据库核实completed/recorded_only；不修改原评价，不补成掌握度。相关Vitest8项、Studio55项单元、真实保存返回/失败重试/旧书签未提交/零作答仅submitted端到端通过。证据在Studio的test-artifacts/save-return/。

## 2026-11-24 分批课件与节点旁结果

章节互动探索默认2个，查看全部后每页3个，可搜索、翻页和收起，避免铺满正文。知识图谱结果卡片恢复跟随节点，在屏幕及容器边缘避让并保留可读高度，仍只读历史，不展示互动练习。

相关Vitest15项、生产Next.js构建通过。Chrome八资源响应样例验证折叠/分页/搜索/移动布局及真实启动；图谱四容器宽度验证节点旁定位和只读结果无练习请求。证据在Studio的test-artifacts/exploration-pagination/及test-artifacts/graph-evidence/。无新增用户作品、无课程或学习结果覆盖。

## 2026-11-24 多知识点证据与默认折叠

正数入口完成的同一会话，若已验签图形分类评价分别证明正数/负数/零，现按同一用户/课程/章节关联到三个节点。必须校验已完成task_id、correct/rule、expected/answer及数值符号，不能只凭课件完成或名称关联。响应增加matched_knowledge_point_id/matched_task_ids；原签名证据、启动关联、主记录及掌握度不变。

图谱默认最近一次摘要、详情关闭，展开每页3条并可收起。Vitest10项、Python证据单元2项、真实历史三个节点各1项任务、未知节点空及四容器浏览器折叠分页通过。证据在Studio test-artifacts/concept-results/和graph-evidence/。

## 2026-11-24 详细报告重新授权

原记录卡片直接链接到 Studio `#report/{sessionId}`，依赖浏览器仍持有 Studio 会话；失效后页面可能落到首页。现点击报告按钮时，Lumate 服务端先按当前用户查询已保存结果与原启动记录，核验课程归属，再向 Studio 申请 `purpose=report` 的限时只读入口。Studio 继续核对外部用户、课程、章节、知识点、任务、资源及历史会话；失败时页面显示中文提示，按钮可重试。没有扩大报告授权范围或修改学习结果。

生产 Next.js 构建与 Studio Resources Vitest 8/8 通过。两服务本地 Docker 重建健康；用已有真实学习结果完成重授权、换取 Studio 会话、读取报告和返回目标，两个接口均返回 200。Chrome 实际显示学习反馈与“返回原学习空间”，截图在 Studio `test-artifacts/report-reentry.png`。后端新增 pytest 回归用例，但环境缺少 pytest，未执行；真实服务联调覆盖了成功路径，前端错误状态另有单测。

## 2026-11-26 PDF互动思考

两侧代码已连接：原文侧栏展开已审核课件、授权iframe、保留PDF阅读状态、保存后可信消息回传及记录刷新。章节页码定位和课件窗口组件共新增7项测试，连同已有StudioResources测试共15项通过；早先含既有unit-utils回归共18项通过。Lumate TypeScript检查与两侧Docker构建通过。补齐既有unit-utils测试样本中已定义类型要求的content_node_id和wrong_attempt_count，未改变该业务实现。

Playwright在真实本地Lumate来源中加载Studio iframe通过，核对Studio响应的frame-ancestors包含登记的Lumate来源、没有冲突X-Frame-Options、没有致命页面错误。截图保存在Studio test-artifacts/pdf-thinking/real-iframe.png。测试没有使用真实儿童资料。

未验收：真实PDF中操作已发布课件、完成服务端规则评价后在PDF界面核对学习结果的完整流程。定位为页/章节级，不宣称自动识别任意原文例题或插图。

### PDF窄侧栏卡片修正

根因：资源卡片按浏览器宽度启用 sm:flex-row，宽屏中的窄PDF侧栏仍使用224px固定封面和横排正文，正文被挤窄，导致封面异常拉高。增加PDF专用compact参数：固定16:9封面，纵向卡片、紧凑内边距、全宽操作按钮，省去重复资源区介绍；普通课程页保持原宽卡片。

TypeScript检查通过；资源卡片和原文互动组件14项测试通过，新增compact模式下的授权启动回调检查。Playwright将实际React组件输出放入应用同源CSS环境，在1280px宽屏中的300/320/390px侧栏逐一检查：无卡片横向溢出、封面16:9、标题正文宽度正常、按钮不越界。截图test-artifacts/pdf-compact/。浏览器布局使用测试资源数据和封面，不冒充真实课程学习验收。Docker已完成更新。
