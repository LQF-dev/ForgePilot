# ForgePilot · 智能生产排程助手

> 打开一月的生产能力页面，把一号线日产能从 200 调到 250。用新产能排一次计划，看看还有哪些产品交不齐，最后导出报告。

助手先展示产能变更差异，保存后请用户核对排程输入。用户选定候选并确认后，系统才保存正式计划。中间可以离开、追问或重算。用户也可以只看试算报告，不修改正式计划。

**连续查数**　试试「查询2027年1月产品A的需求量」→「那产品B呢？」→「它的优先级呢？」。也可以在查到需求后问「那2月份呢？」和「比1月份增加了多少？」。示范数据只预置了 1 月，跨月对比需要两个月都有数据。未查到记录时不会按零计算。

同一会话、页面状态不变时，可以在 30 分钟内接着上一轮成功的单项查询，切换月份、产品、产线、日期或兼容指标。同月查询多个产品后追问“它的优先级呢？”，助手会请你选择产品，直接回复“B”即可。在线模型处理明确的查数请求时，如果没有调用查询工具，系统会重试一次，仍未取得结果则提示无法核实。每次查询都会重新校验权限并读取数据。排程、报告、页面指令和明确查数跳过聊天原文加载。普通模型问答默认最多携带 10 轮，包含当前问题共 16,000 字符，可用 `FORGEPILOT_CHAT_HISTORY_MAX_TURNS` 和 `FORGEPILOT_CHAT_HISTORY_MAX_CHARS` 调整。

**当前阶段 6.6 · 发布验收与开源审查**　沿用 PostgreSQL 0014。先读 [86 独立部署](docs/86-release.md)，再按 [87 全量演练](docs/87-release-lab.md) 从源码包重建，最后用 [88 CI 与发布审查](docs/88-release-review.md) 检查交付范围。本地演练仅生成内部候选，不自动发布。

**阶段 6.5 · 数据库备份、灾难恢复与一致性校验**　沿用 ForgePilot PostgreSQL 0014。先看 [83 加密备份](docs/83-backup.md)，再做 [84 隔离恢复](docs/84-recovery.md)，最后看 [85 对账与排错](docs/85-consistency.md)。日常练习用 drill，正式恢复仅允许空白目标。

**阶段 6.4 · [运行监控](http://127.0.0.1:15173/#members)**　管理员进入成员与权限，点击「运行监控」。ForgePilot PostgreSQL 0014。参阅 [80 操作入门](docs/80-monitor-lab.md)、[81 链路与告警](docs/81-monitor-trace.md)、[82 压测与回归](docs/82-load-test.md)。

**Worker 故障排查**　[93 · 进程恢复、聊天 SSE 与排程作业续租](docs/93-worker-recovery.md) 说明三个排程执行线程怎样领取作业、协调线程怎样回收和合并，以及整个进程退出时用户会看到什么。

**阶段 6.3 · [外部结果核查](http://127.0.0.1:15173/#planning)**　ForgePilot PostgreSQL 0013。默认本地排程，外部引擎可选。参阅 [77 超时演练](docs/77-unknown-lab.md)、[78 状态流转](docs/78-unknown-state.md)、[79 接口与排查](docs/79-unknown-recovery.md)。

**阶段 6.2 · [操作审计](http://127.0.0.1:15173/#members)**　管理员进入成员与权限，点击「操作审计」。ForgePilot PostgreSQL 0012。参阅 [74 操作实验](docs/74-audit-lab.md)、[75 追踪流程](docs/75-audit-chain.md)、[76 验证与排查](docs/76-audit-checks.md)。

**阶段 6.1 · [成员与权限](http://127.0.0.1:15173/#members)**　ForgePilot PostgreSQL 0011。原账号保留管理和计划能力。请按顺序学习 [71 角色分配](docs/71-rbac.md)、[72 工作空间隔离](docs/72-workspaces.md)、[73 工具授权与人工确认](docs/73-tool-authorization.md)。

**阶段 5.6 · [聊天驱动报告](http://127.0.0.1:15173/#chat)**　ForgePilot PostgreSQL 0010。发送「生成 2027 年 1 月排程报告，和上一版对比，导出 Excel 和 PDF」。参阅 [68 操作与迁移](docs/68-chat-reports.md)、[69 来源选择与工具调用](docs/69-chat-report-tool.md)、[70 恢复与重试](docs/70-chat-report-recovery.md)。

**阶段 5.5 · [报告中心](http://127.0.0.1:15173/#reports)**　沿用 ForgePilot PostgreSQL 0009。按顺序阅读 [65 使用与查数](docs/65-report-center.md)、[66 历史版本](docs/66-report-history.md)、[67 进度、重试与下载](docs/67-report-actions.md)。

**阶段 5.4 · 异步报告与第四阶段**　ForgePilot PostgreSQL 0009。在[排程工作台](http://127.0.0.1:15173/#planning)选择已确认且待操作的正式计划，点击「后台生成报告」。参阅 [62 状态机](docs/62-report-state.md)、[63 迁移与重启恢复](docs/63-report-recovery.md)、[64 单独重试](docs/64-report-retry.md)。

**阶段 5.3 · Excel 与 PDF 导出**　在 backend 目录执行 `uv run --locked python -X utf8 -m app.reports.lesson --export both`。在 `.local/reports` 查看压缩包。参阅 [60 导出与核对](docs/60-report-export.md) 和 [61 文件渲染与测试](docs/61-report-rendering.md)。

**阶段 5.2 · AI 报告分析与智能摘要**　在 backend 目录运行 `uv run --locked python -X utf8 -m app.reports.lesson --analysis demo` 体验本地摘要。见 [58 DeepSeek 与结构化输出](docs/58-report-ai.md) 和 [59 证据复核与失败降级](docs/59-report-evidence.md)。

**阶段 5.1 · 排程报告数据与版本对比**　在 backend 目录运行 `uv run --locked python -X utf8 -m app.reports.lesson` 手算一月样例，加 `--live` 读取学习账号已有的排程。沿用 ForgePilot PostgreSQL 0008。参阅 [55 来源快照与运行方法](docs/55-report-data.md)、[56 指标手算](docs/56-report-metrics.md)、[交互练习](docs/56-report-lab.html) 和 [57 版本对比与自动化测试](docs/57-report-comparison.md)。

**阶段 4.6 · [聊天排程](http://127.0.0.1:15173/#chat)**　ForgePilot PostgreSQL 0008。新建会话发送「生成2027年1月生产计划」。按顺序学习 [51 从聊天到正式计划](docs/51-chat-scheduling.md)、[52 排程工具与卡片](docs/52-planning-chat-tool.md)、[53 私有试算与保存重算](docs/53-planning-trials.md)、[54 历史分支与冲突](docs/54-planning-branches.md)。

**阶段 4.5 · [排程工作台](http://127.0.0.1:15173/#planning)**　沿用排程作业和任务表。请按顺序阅读 [48 创建排程与对比方案](docs/48-planning-workbench.md)、[49 实时进度与 SSE](docs/49-planning-events.md)、[50 正式确认与恢复](docs/50-planning-confirm-recovery.md)。

**阶段 4.4 · 异步排程**　迁移 0007 引入策略作业。按顺序学习 [45 并发 Worker 与操作演示](docs/45-planning-worker.md)、[46 租约、心跳与失败重试](docs/46-planning-lease.md)、[47 结果归并与故障恢复](docs/47-planning-merge.md)。在 backend 下用 `uv run --locked python -X utf8 -m app.planning.lesson jobs 任务编号` 查看各策略进度。

**阶段 4.3 · PostgreSQL 排程任务恢复**　迁移 0006 引入任务表。在 backend 目录运行 `uv run --locked python -X utf8 -m app.planning.lesson prepare`，用学习账号创建任务并选中候选。退出后用 list、restore、continue 练习跨会话恢复。

[42 建表与上手实验](docs/42-planning-postgres.md) · [43 start、restore、resume、save](docs/43-planning-lifecycle.md) · [44 服务重启、版本冲突和幂等](docs/44-planning-recovery.md)

**阶段 4.2 · 生产排程业务状态机**　在 backend 目录运行 `uv run --locked python -X utf8 -m app.planning.demo`。使用内存快照演示输入选择、方案对比、确认和非法操作拦截。进程结束后不保留任务。

[39 跟踪一次排程](docs/39-planning-machine.md) · [40 Stage、Status、State](docs/40-stage-status-state.md) · [41 流转和非法操作实验](docs/41-planning-guards.md)

**阶段 4.1 · 生产排程计算引擎**　在 backend 目录运行 `uv run --locked python -X utf8 -m app.scheduling.demo`。离线演示可直接比较 v1 和 v2。登录后可按指定版本调用只读试算接口，沿用数据库 0005。

[36 输入与运行](docs/36-scheduling-inputs.md) · [37 三种策略手算](docs/37-scheduling-strategies.md) · [交互演示](docs/37-walkthrough.html) · [38 校验、接口与测试](docs/38-scheduling-validation.md)

**阶段 3.4 · 规则路由**　[当前指令与权限](docs/command-routing.md)。每轮最多发出一条页面指令，或生成一份单记录修改草稿。旧步骤记录保留回执和恢复能力。以下三个章节记录旧版串行计划机制。

[33 拆解复合指令](docs/33-planner.md) · [34 按顺序执行](docs/34-supervisor.md) · [35 失败恢复与 SQL 实验](docs/35-plan-recovery.md)

**阶段 3.3 · 单条草稿确认**　发送「将2027年1月L1日产能调整为250件」查看原值和新值。也可以发送「打开2027年1月L1的编辑窗口」手动填写。提交草稿后仍需点击「确认修改」。以下章节记录旧表单流程。

[31 表单预填与实时差异](docs/31-form-prefill.md) · [32 核对、确认与恢复实验](docs/32-form-confirmation.md)

**阶段 3.2 · AI 页面导航**　在[聊天窗口](http://127.0.0.1:15173/#chat)发送「打开2027年1月生产能力页面，筛选支持产品B的产线并定位L2」。页面加载、筛选和高亮后，助手根据浏览器回执反馈结果。本阶段沿用数据库结构 0005。

[28 工具参数与页面实验](docs/28-ui-tool.md) · [29 SSE 与回执](docs/29-page-events.md) · [30 前端执行器与排错](docs/30-page-executor.md)

**阶段 3.1 · 业务页助手与页面上下文**　打开[基础数据](http://127.0.0.1:15173/#inputs)，选中生产能力中的 L2，问「我选中了哪条记录？」。升级至 0005 的步骤见第 25 章。窄屏点「AI 助手」打开侧栏。

[25 助手侧栏](docs/25-assistant-sidebar.md) · [26 页面注册中心](docs/26-page-registry.md) · [27 页面上下文](docs/27-page-context.md)

**阶段 2.4 · 工具调用过程**　在[聊天页](http://127.0.0.1:15173)发送「查询2027年1月的四类基础数据」。展开每个工具查看参数、执行状态、批次耗时和返回结果。旧轮次不会补录工具信息。

[22 页面实验](docs/22-tool-trace-lab.md) · [23 代码链路与 SSE](docs/23-tool-trace-flow.md) · [24 恢复、SQL 与排错](docs/24-tool-trace-debug.md)

**阶段 2.3 · 修改草稿与月度版本**　在[聊天页](http://127.0.0.1:15173)发送「把2027年1月产品A的需求改为350件」。核对差异，点击确认后才保存。每次只处理一条已有记录。打开[基础数据](http://127.0.0.1:15173/#inputs)查看当前数据和只读历史。

[19 操作实验](docs/19-draft-lab.md) · [20 从模型到人工确认](docs/20-draft-flow.md) · [21 版本、并发与恢复](docs/21-draft-versions.md)

**阶段 2.2 · 只读 Tool Calling**　在[聊天页](http://127.0.0.1:15173)选择离线演示或已配置的在线模型，输入「请分别查询 2027 年 1 月的生产需求、生产能力、工作日历和产品优先级」。离线模式使用规则识别，在线模式允许模型调用四个只读工具。选用外部模型时，问题、最近上下文及查询结果可能发送给该提供商。

[16 工具注册与参数提取](docs/16-tool-calling.md) · [17 一次完整调用](docs/17-tool-loop.md) · [18 实验和排错](docs/18-tool-lab.md)

**阶段 2.1 · 基础数据维护**　登录后点击「基础数据」，进入[月度维护页](http://127.0.0.1:15173/#inputs)。默认展示 2027 年 1 月的虚构样例。四个页签可手动增删改查。详见[阶段 2.1 学习指南](docs/14-inputs.md)。

**阶段 1 已有可运行的本地聊天服务。** 支持个人账号、会话历史、SSE 续读和四种模型适配。默认使用离线演示。计划生成与报告导出属于后续阶段。Docker Compose 已通过配置校验，容器运行验收待完成。

[阶段 1 学习入口](docs/08-stage1.md) · [账号隔离](docs/09-auth.md) · [配置模型](docs/10-models.md) · [查看数据库](docs/11-storage.md) · [理解 SSE](docs/12-sse.md) · [前端与测试](docs/13-ui-tests.md)

## 快速开始

[阶段 0 分步教程](docs/07-stage0.md)包含环境要求、Docker 路径、代码阅读顺序、数据库查询与故障练习。Windows x64 在根目录打开 PowerShell 7，准备 Python 3.12、uv、Node.js 24。

```powershell
python scripts/install_pg.py
npm.cmd --prefix web ci
./scripts/postgres.ps1 start
python scripts/dev.py
```

访问 [本机聊天页](http://127.0.0.1:15173)。首次使用点击「创建账号」，登录后从离线演示开始。已有实例运行时无需重复启动。修改模型配置后，在根目录运行 `python scripts/dev.py --stop` 再执行 `python scripts/dev.py`。专用数据库只使用本机 55432 或 Compose 内网。不要提交 .env 和 .local。

## 后续业务设计

示例使用虚构的单厂数据。默认以一个工作空间代表一家工厂，以月为计划周期，以日为排程粒度。

|核心功能|用户看见什么|主要执行者|
|---|---|---|
|约束维护|需求、产能、工作日历、优先级的版本与差异|Constraint Agent|
|计划生成|输入快照、排程进度、候选对比、正式版本|Planning Agent|
|页面操作|导航、筛选、定位、编辑窗口与回执|规则路由与前端执行器|
|报告生成|满足率、产能利用率、缺口、方案差异、PDF 与 Excel|Report Agent|

四项能力共用会话、工具注册表、身份权限、事件流与持久化任务。新聊天指令由本地规则路由，通用模型只获得查询工具。排程器计算数量，领域服务验证结果并提交变更。

## 四个阶段，一条任务记录

`input_selection` → `plan_comparison` → `plan_confirmed` → `report_exported`

输入选择、方案对比、计划已确认是三个可以等人决定的阶段。正式报告导出完成后显示结果。用户也可以在确认计划后直接结束。

Stage 决定显示哪张卡，Status 说明当前等人还是等后台，State 记录版本、候选和已选项。刷新时用 `restore()` 读取快照，点击按钮才用 `resume()` 推进。只有计划生成采用这套业务阶段，另外三项功能使用草稿、页面回执和异步作业。

## 从一个例子开始

1. [业务设计](docs/02-domain.md)用两条线、三个产品和两个工作日说明为什么会少交 100 件。
2. [状态机规范](docs/04-state-machine.md)追踪一次从试算、改产能到确认和导出的完整任务。
3. [验收场景](docs/05-acceptance.md)检验两个窗口同时确认、服务重启或报告失败时会发生什么。

[能力清单](docs/01-capabilities.md)定义范围，[系统架构](docs/03-architecture.md)定义模块与接口，[实施与学习路线](docs/06-roadmap.md)给出交付顺序。

开源版本使用独立实现、通用模型接口和虚构数据。发布前检查依赖许可、提交历史、截图、密钥和样例来源。项目名与许可证待正式发布前核定。
