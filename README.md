<h1 align="center">ForgePilot</h1>
<p align="center"><strong>面向制造业生产计划与智能排程的工业级 AI Agent</strong><br>
Industrial AI Agent for Production Planning &amp; Scheduling</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-087F70"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB">
  <img alt="Vue 3" src="https://img.shields.io/badge/Vue-3-398565">
  <img alt="PostgreSQL 16" src="https://img.shields.io/badge/PostgreSQL-16-4169E1">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-1674C4">
</p>

<p align="center">
  <a href="#排程示例">排程示例</a> ·
  <a href="#技术亮点">技术亮点</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#场景实战">场景实战</a> ·
  <a href="docs/86-release.md">部署指南</a> ·
  <a href="#文档中心">文档中心</a>
</p>

## 工业 Agent 能帮计划员做什么？

一月要交 800 件货，两条生产线排满也只能做 700 件。计划员得先弄清楚，缺的 100 件会落在哪个产品上。车间又给了一个选择。

> 一号线每天能多做 50 件。按这个产能再排一次，能全部交齐吗？

要回答这个问题，得查工作日历，核对每条线能做哪些产品，再把订单按天排到产线上。工业 Agent（智能体）可以接手这些步骤。它根据计划员的要求查询生产数据，调用排程引擎计算，再把可选方案交给人来定。

ForgePilot 专注于生产计划与排程。项目从真实制造业务中选取了这段流程，简化为一家工厂、两条产线和三种产品，方便你用虚构数据在本地走完一遍。

在车间正式确认增产之前，计划员可以放心试算。**试算不会改动现行计划。** 即使中途关掉页面，回来也能接着比较方案。

## 排程示例

在聊天窗口输入「生成 2027 年 1 月生产计划」，核对数据后开始排程。三种排程策略算出了两套不同的方案。

![排程工作台对比两套方案，方案 A 缺 100 件产品 B，方案 B 缺 100 件产品 C](docs/assets/planning/compare.png)

产品 A 只能在一号线生产，产品 C 只能在二号线生产。优先级最高的产品 B 两条线都能做。两套方案的总产量相同，区别在于**先保证谁的订单**。

- **方案 A** 先安排只能在一条线上生产的 A 和 C，最后 B 还差 100 件。
- **方案 B** 优先满足 B 的订单，最后 C 还差 100 件。

选方案 B 作为对照，再试着问「把 L1 日产能从 200 件提高到 250 件，重新试算」。

| 一月计划 | 原方案 B | 试算结果 |
| --- | ---: | ---: |
| 排产量 | 700 件 | 800 件 |
| 产品 C 的缺口 | 100 件 | 0 件 |
| 需求满足率 | 87.5% | 100% |

**这次能交齐。** 示例日历里有两个工作日，一号线每天多做 50 件 B，二号线就能腾出产能，补齐 100 件 C。

计划员可以直接导出 Excel 或 PDF 对比报告。决定采用新产能后，再保存变更、重新排程，核对并确认正式计划。

<details>
<summary>查看工作台操作动图 · 创建任务、对比方案、核对未满足需求</summary>

![计划员选择三种策略，比较排程结果，并在写入前核对原方案 B 的 100 件缺口](docs/assets/planning/workflow.gif)

</details>

## 技术亮点

- **一句「确认」不能让试算变成正式计划。** 用原生 Python 状态机编排工作流，无需 LangGraph。写入前校验输入版本、候选方案和人工确认，拦截旧页面提交。
- **追问沿用条件，数字每次重查。** 「那产品 B 呢？」只继承上次查询的月份和指标。结构化上下文来自工具事件，无需翻读聊天记录，查不到也不会报成 0。
- **一条指令可以零次调用大模型。** 「打开生产能力页面，定位 L1」由本地规则直接处理。每个页面都有操作白名单，明确能筛选什么、能改哪些字段。
- **页面操作有回执，数据修改有预览。** 查完产能，可以让助手定位产线、预填表单。浏览器回传执行结果，计划员核对「200 → 250 件/天」后才保存。
- **三种策略并行算，相同方案只看一次。** 主控入口分派查询、页面操作、排程和报告任务。排程协调线程按生产明细合并相同结果，保留每套方案对应的策略。
- **模型可以换，排程规则保持一致。** OpenAI、DeepSeek、Gemini 和 Anthropic 共用同一套业务工具。独立排程引擎负责计算，离线也能跑通示例。
- **断线能续读，失联的作业能接手。** 浏览器按事件编号补读进度。后台用心跳和租约跟踪作业，协调线程回收过期任务，原执行线程恢复后也无法覆盖新结果。
- **一次请求慢在哪、用了多少 Token，都有记录可查。** 运行监控分别统计排队、首字响应和排程耗时，调用记录保留模型名称及服务商返回的输入、输出 Token 数。

## 快速开始

准备 Git、Python 3.12 和带 Compose 的 Docker。首次部署在终端执行以下命令。已有 `.env` 时跳过初始化命令。

```bash
git clone https://github.com/LQF-dev/ForgePilot.git
cd ForgePilot
python scripts/init_env.py
docker compose up -d --build
python scripts/smoke.py
```

看到 `ForgePilot demo OK` 后，打开 [本地应用](http://127.0.0.1:18080)，创建账号并登录。选择「离线演示」即可体验示例数据，无需外部模型密钥。

试着先问「查询 2027 年 1 月产品 A 的需求量」，接着问「那产品 B 呢？」，再发送「生成 2027 年 1 月生产计划」。

使用 `docker compose down` 停止服务并保留数据卷。Windows 本机安装和启动检查见[部署指南](docs/86-release.md)。

> [!IMPORTANT]
> 默认演示配置仅供本机体验。接入生产数据前，请配置访问权限、网络、密钥和备份策略。启用外部模型时，问题、会话上下文及工具查询结果可能发送给模型提供商。

## 排程策略

- **需求优先**　先排可用产线少的产品，产线选择一样多时，先排需求量大的产品。
- **优先级优先**　先给优先级高的产品分配产能。
- **均衡生产**　沿用需求优先的月度分配，尽量减小同一条产线每天的产量波动。

这三种策略采用启发式规则，不保证全局最优。想知道为什么示例里三种策略只产生两套方案，可以跟着[排程策略详解](docs/37-scheduling-strategies.md)手算一次。

## 系统架构

```mermaid
flowchart TB
    UI["Vue 3 · 对话助手 / 基础数据 / 排程工作台 / 报告中心"]
    API["FastAPI · 身份认证 / 工作空间 / 权限校验"]
    Agent["主控入口 · 结构化上下文 / 规则路由 / 工具授权"]
    Model["可选的大语言模型"]
    Inputs["基础数据与变更草稿"]
    Plan["排程状态机与方案确认"]
    Reports["报告快照与版本对比"]
    Worker["后台 Worker · 排程计算 / 报告生成"]
    DB[("PostgreSQL · 业务版本 / 任务 / 事件 / 审计")]
    UI <-->|HTTP / SSE| API
    API --> Agent
    Agent <-->|按需调用| Model
    Agent --> Page["页面指令与执行回执"]
    Page <--> UI
    Agent --> Inputs
    Agent --> Plan
    Agent --> Reports
    Inputs --> DB
    Plan --> DB
    Reports --> DB
    DB <--> Worker
```

<details>
<summary>连续问数怎样接上上一句？</summary>

「查询 2027 年 1 月产品 A 的需求量」→「那产品 B 呢？」→「它的优先级呢？」

第二次查询保留月份和指标，把产品换成 B。第三次保留月份和产品 B，把指标换成优先级。如果上次同时查了 A 和 B，助手会请你选定产品。

[查询上下文](backend/app/query_context.py)取自同一会话上一轮的工具事件，要求页面上下文一致、上一轮完成未超过 30 分钟。每次查询都会重新校验权限并读取数据。

</details>

<details>
<summary>断网、进程退出和重复提交分别怎么处理？</summary>

- **浏览器断网**　重连后，[事件接口](backend/app/chat.py)从上次收到的事件编号继续推送，补齐漏掉的回答片段。
- **模型生成中断**　若后台进程退出，已保存的回答仍可查看。原模型生成无法续接，超时后系统会标记失败。
- **排程作业失联**　[Worker](backend/app/worker.py)每 5 秒上报心跳。执行线程领取作业后定期续租，协调线程回收[租约过期的作业](backend/app/planning/jobs.py)。旧执行线程即使恢复，也不能覆盖新结果。
- **重复提交**　系统用同一个操作编号识别重试。若外部排程引擎超时，先[核查执行结果](docs/79-unknown-recovery.md)，避免重复下发。

</details>

<details>
<summary>怎样查到一次请求慢在哪里？</summary>

管理员打开「成员与权限 → 运行监控」，查看聊天排队、首字响应和排程耗时。P95 表示 95% 的样本耗时不超过这个值。结合[监控统计](backend/app/monitoring.py)和[模型调用记录](backend/app/spans.py)，可以排查任务是否在排队、工具是否失败，以及模型响应花了多久。

</details>

<details>
<summary>技术栈与源码目录</summary>

前端使用 Vue 3、TypeScript 和 Vite，后端使用 Python 3.12、FastAPI 与 SQLAlchemy，数据存储使用 PostgreSQL 16，数据库迁移由 Alembic 管理。

```text
backend/app/
├── tools/             业务工具
├── inputs/            生产基础数据与变更草稿
├── planning/          任务状态、候选方案与确认
├── scheduling/        排程策略与计算引擎
├── reports/           报告分析、渲染与导出
├── worker.py          后台任务执行
├── rbac.py            角色与权限
├── audit.py           操作审计
└── monitoring.py      运行监控
web/src/               Web 客户端
scripts/               部署、检查与运维脚本
docs/                  场景实战与技术文档
```

</details>

## 场景实战

**[从登录到排程交付，跟读八个业务场景的后端源码](docs/我自己总结的/90-backend-scenarios.md)**

沿用上面的 1 月生产计划，从一次点击或一句指令出发，跟踪 API 请求、Worker 执行、数据库变化和前端反馈。每个场景都可以独立跳转。

| 场景 | 跟着代码回答的问题 |
| --- | --- |
| [01　登录并查询生产数据](docs/我自己总结的/90-backend-scenarios.md#scene1) | 如何识别当前用户、检查权限并调用四类查询工具？ |
| [02　打开生产能力页面并定位 L1](docs/我自己总结的/90-backend-scenarios.md#scene2) | 浏览器如何接收指令并告诉 Agent 是否执行成功？ |
| [03　生成月度生产计划](docs/我自己总结的/90-backend-scenarios.md#scene3) | 三个策略作业如何生成两套候选方案？ |
| [04　调整产能并重新试算](docs/我自己总结的/90-backend-scenarios.md#scene4) | 试算如何与生效数据隔离？ |
| [05　确认正式计划](docs/我自己总结的/90-backend-scenarios.md#scene5) | 从选择候选到写入正式计划，系统做了哪些校验？ |
| [06　对比版本并导出报告](docs/我自己总结的/90-backend-scenarios.md#scene6) | 如何选择基准，复核指标并生成 Excel 和 PDF？ |
| [07　断网、重启、超时与重复点击](docs/我自己总结的/90-backend-scenarios.md#scene7) | 哪些任务可以恢复，如何避免重复写入？ |
| [08　排查迟迟未返回的结果](docs/我自己总结的/90-backend-scenarios.md#scene8) | 管理员如何定位排程卡在哪一步？ |

## 文档中心

| 主题 | 指南 |
| --- | --- |
| 安装与部署 | [本机安装与 Docker Compose](docs/86-release.md) |
| 排程计算 | [输入数据](docs/36-scheduling-inputs.md) · [策略手算](docs/37-scheduling-strategies.md) · [校验与测试](docs/38-scheduling-validation.md) |
| 访问控制 | [角色分配](docs/71-rbac.md) · [工作空间](docs/72-workspaces.md) · [工具授权](docs/73-tool-authorization.md) |
| 审计与运维 | [操作审计](docs/74-audit-lab.md) · [运行监控](docs/80-monitor-lab.md) · [压测与回归](docs/82-load-test.md) |
| 故障处理 | [Worker 恢复](docs/93-worker-recovery.md) · [外部结果核查](docs/79-unknown-recovery.md) · [加密备份](docs/83-backup.md) · [隔离恢复](docs/84-recovery.md) |

## 许可证

ForgePilot 采用 [MIT License](LICENSE)。
