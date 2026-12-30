<p align="center">
  <img src="online-docs/assets/ForgePilot-logo.png" width="96" height="96" alt="ForgePilot Logo">
</p>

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
  <a href="#排生产计划示例">排程示例</a> ·
  <a href="#技术亮点">技术亮点</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#场景实战">场景实战</a> ·
  <a href="online-docs/01-本地安装与部署.md">部署指南</a> ·
  <a href="#文档中心">文档中心</a>
</p>

## 工业 Agent 能帮计划员做什么？

一月要交 800 件货，两条生产线排满也只能做 700 件。计划员得先弄清楚，缺的 100 件会落在哪个产品上。车间又给了一个选择。

> 一号线每天能多做 50 件。按这个产能再排一次，能全部交齐吗？

要回答这个问题，得查工作日历，核对每条线能做哪些产品，再把订单按天排到产线上。工业 Agent（智能体）可以接手这些步骤。它根据计划员的要求查询生产数据，调用排程引擎计算，再把可选方案交给人来定。

ForgePilot 专注于生产计划与排程。项目从真实制造业务中选取了这段流程，简化为一家工厂、两条产线和三种产品，方便你用虚构数据在本地走完一遍。

基于真实生产环境中的制造业业务流程，带你从零构建一个集智能问数、业务操作与自动排程于一体的工业级 AI Agent，深入实践 Agent Harness 的设计理念，掌握如何将 AI 能力稳定、可控地嵌入真实业务场景。

## 技术亮点

- **业务状态机**　采用原生 Python 手写状态机编排工作流，无需依赖 LangGraph。通过预定义的业务规则与状态流转约束 AI 的执行边界，确保业务流程可控、可追溯、可恢复
- **结构化查询上下文**　将月份、产品、生产指标等业务信息提取为结构化上下文，支持多轮对话中的条件继承与动态切换。每次追问都基于最新业务数据重新查询，避免全量聊天记录输入LLM带来的额外Token消耗
- **意图识别与操作白名单**　基于规则白名单识别用户意图，为每个业务页面精确定义允许执行的操作和可修改的字段。常规业务指令由本地规则直接处理，按需调用 LLM，降低响应延迟与 Token 消耗
- **智能问数与页面操作**　将业务查询与页面操作封装为工具，根据用户意图自动匹配目标页面与对应工具，直接查询数据库或执行页面操作，仅在需要语义理解与复杂分析时调用 LLM，提升响应速度，降低 Token 消耗
- **多agent协作**　采用一个 Super Agent + 多个协助 Agent 的模式，由主 Agent 识别意图并分配任务，其他 Agent 各司其职
- **任务编排与并行排程** 采用协调者模式，并行执行需求优先、优先级优先与均衡生产三种排程策略，由协调者线程统一跟踪任务进度、归并计算结果、去重候选方案
- **多模型适配**　支持 OpenAI、DeepSeek、Gemini 和 Anthropic。切换模型不影响独立排程引擎的计算规则，离线也能跑通示例
- **断流续读与故障恢复**　通过 SSE 心跳保活与事件序号实现断线重连、断点续读。结合 Worker 心跳、任务租约与协调者监控机制，自动识别异常作业并回收重试，保障长任务的持续执行与故障恢复
- **并发控制**traceid 幂等键 结合幂等键、数据库行级锁与版本校验，防止重复提交、并发写入冲突及旧数据覆盖。通过 Trace ID 串联请求与业务执行链路，实现全过程追踪与异常定位。
- **用户权限隔离** 基于角色权限模型与工作空间隔离机制，精细控制用户的数据访问、页面操作、工具调用及业务审批权限。Agent 执行操作时继承当前用户权限，防止越权查询与跨空间数据访问。
- **全链路监控与可观测性** 基于 Trace ID 串联用户请求、意图识别、工具调用、模型推理与异步任务，通过关键节点埋点记录执行耗时、Token 消耗及异常信息，支持业务链路回溯与性能瓶颈定位。

## 排生产计划示例

打开 **基础数据 → 生产需求**，选择 **2027 年 1 月**。页面显示本月需求 800 件，产能上限 700 件。点击右下角的机器人图标，打开 **ForgePilot AI**，在同一个聊天框里完成下面四步。

![从基础数据页打开聊天框，查询排程约束、生成一月计划、调整产能并确认，最后在报告中心查看 PDF 生成结果](online-docs/assets/从基础数据到排程报告.gif)

**1. 查清排程约束**

> 查询 2027 年 1 月的生产需求、生产能力、工作日历和产品优先级

助手调用四个查询工具。示例中只有两个开工日，一号线（L1）每天能做 200 件，二号线（L2）每天能做 150 件。产品 A 只能在 L1 生产，C 只能在 L2 生产，优先级最高的 B 两条线都能做。

**2. 生成生产计划**

> 生成 2027 年 1 月生产计划

核对月份和数据版本，点击「创建并开始排程」。三种策略算出两套方案，都能排 700 件。方案 A 优先安排产线选择少的产品，B 缺 100 件。方案 B 优先保障 B，C 缺 100 件。

**3. 调整产能，先试算再确认**

> 把 L1 日产能改为 250 件再试算

核对「200 → 250 件/天」，点击「仅试算」。两个开工日里，L1 可以多做 100 件 B，L2 就能腾出产能补齐 100 件 C。此时生效数据仍保持原样。

确认车间能增产后，点击「保存约束并重算」，选择重算后的方案，依次点击「核对正式计划」和「确认写入正式计划」。

**4. 生成排程报告**

> 生成 2027 年 1 月排程报告

核对报告来源为刚确认的正式计划，点击「确认生成报告」。摘要和 PDF 生成后，点击「在报告中心查看」，即可核对结果或预览 PDF。

| 月度指标 | 调整前 | 正式计划 |
| --- | ---: | ---: |
| 排产量 | 700 件 | 800 件 |
| 交付缺口 | 100 件 | 0 件 |
| 需求满足率 | 87.5% | 100% |

## 快速开始

先配置大模型，再任选一种方式启动。Windows 本机运行 Python 选**方式 A**，使用 Docker Compose 选**方式 B**。两种方式共用 `.env` 配置，数据库各自独立。

### 第一步　配置大模型 API Key

准备 Git 和 Python 3.12。首次下载项目时执行以下命令。已有项目可直接进入仓库根目录，已有 `.env` 则跳过初始化。

```bash
git clone https://github.com/LQF-dev/ForgePilot.git
cd ForgePilot
python scripts/init_env.py
```

打开项目根目录的 `.env`，填写模型提供商的 **API Key 和模型 ID**。以 DeepSeek 为例，把等号右侧替换成你的实际配置。

```dotenv
FORGEPILOT_DEEPSEEK_KEY=你的API密钥
FORGEPILOT_DEEPSEEK_MODEL=你的模型ID
```

使用 OpenAI、Gemini 或 Anthropic 时，在 `.env` 中填写对应的 `_KEY` 和 `_MODEL`。两项都填好后，启动服务即可在助手的下拉列表中选择该模型。

- **先体验离线排程**　模型配置可以留空，启动后选择「离线演示」即可。
- **保管好密钥**　保留脚本生成的数据库密码 `FORGEPILOT_PASSWORD`。密钥只填在本机的 `.env`，请勿写入[公开配置模板](.env.example)或提交到 Git。

### 方式 A　用 Python 在本机启动

适用于 Windows x64。另需安装 PowerShell 7、uv 和 Node.js 24（含 npm）。在项目根目录打开 PowerShell。

**首次安装**时，下载项目专用的 PostgreSQL 16 并安装前端依赖。

```powershell
python scripts/install_pg.py
npm.cmd --prefix web ci
```

**启动服务**时，先启动数据库并通过 uv 准备后端环境，再用 Python 一次启动前端、API 和后台 Worker。

```powershell
.\scripts\postgres.ps1 start
python scripts/dev.py
```

保持终端运行，打开 [ForgePilot 本地应用](http://127.0.0.1:15173)。如果数据库已初始化且正在运行，直接执行 `python scripts/dev.py` 即可。

<details>
<summary>检查本地服务、重启或停止</summary>

另开一个 PowerShell 窗口，在项目根目录执行 `python scripts/smoke.py 15173`。看到 `ForgePilot demo OK` 表示服务已就绪。

修改模型配置后，执行 `python scripts/dev.py --stop`，再运行 `python scripts/dev.py`。如果要关闭应用和数据库，依次执行以下命令。

```powershell
python scripts/dev.py --stop
.\scripts\postgres.ps1 stop
```

</details>

### 方式 B　用 Docker Compose 启动

确认 Docker 已运行并安装了 Compose 插件。在项目根目录执行以下命令，容器会启动数据库、前端、API 和 Worker。

```bash
docker compose up -d --build
python scripts/smoke.py
```

看到 `ForgePilot demo OK` 后，打开 [ForgePilot 容器应用](http://127.0.0.1:18080)。如果修改过 `FORGEPILOT_WEB_PORT`，请使用对应端口访问，并将端口号传给 `smoke.py`。

- 修改 `.env` 后，执行 `docker compose up -d` 使新配置生效。
- 停止服务并保留数据库卷，执行 `docker compose down`。

### 第一次使用

创建账号并登录，进入「基础数据 → 生产需求」，点击右下角的机器人图标。在聊天框顶部选择已配置的模型或「离线演示」，输入「查询 2027 年 1 月的四类基础数据」，再按[排生产计划示例](#排生产计划示例)生成计划和报告。

更多安装与检查步骤见[部署指南](online-docs/01-本地安装与部署.md)。

> [!IMPORTANT]
> 默认演示配置仅供本机体验。接入生产数据前，请配置访问权限、网络、密钥和备份策略。启用外部模型时，问题、会话上下文及工具查询结果可能发送给模型提供商。

## 排程策略

- **需求优先**　先排可用产线少的产品，产线选择一样多时，先排需求量大的产品。
- **优先级优先**　先给优先级高的产品分配产能。
- **均衡生产**　沿用需求优先的月度分配，尽量减小同一条产线每天的产量波动。

这三种策略采用启发式规则，不保证全局最优。想知道为什么示例里三种策略只产生两套方案，可以跟着[排程策略详解](online-docs/04-三种排程策略怎么算.md)手算一次。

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
- **重复提交**　系统用同一个操作编号识别重试。若外部排程引擎超时，先[核查执行结果](online-docs/15-如何排查外部排程无响应.md)，避免重复下发。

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
online-docs/           场景实战与技术文档
```

</details>

## 场景实战

**[从登录到排程交付，跟读八个业务场景的后端源码](online-docs/02-从查询到排程报告的八个实战场景.md)**

沿用上面的 1 月生产计划，从一次点击或一句指令出发，跟踪 API 请求、Worker 执行、数据库变化和前端反馈。每个场景都可以独立跳转。

| 场景 | 跟着代码回答的问题 |
| --- | --- |
| [01　登录并查询生产数据](online-docs/02-从查询到排程报告的八个实战场景.md#scene1) | 如何识别当前用户、检查权限并调用四类查询工具？ |
| [02　打开生产能力页面并定位 L1](online-docs/02-从查询到排程报告的八个实战场景.md#scene2) | 浏览器如何接收指令并告诉 Agent 是否执行成功？ |
| [03　生成月度生产计划](online-docs/02-从查询到排程报告的八个实战场景.md#scene3) | 三个策略作业如何生成两套候选方案？ |
| [04　调整产能并重新试算](online-docs/02-从查询到排程报告的八个实战场景.md#scene4) | 试算如何与生效数据隔离？ |
| [05　确认正式计划](online-docs/02-从查询到排程报告的八个实战场景.md#scene5) | 从选择候选到写入正式计划，系统做了哪些校验？ |
| [06　对比版本并导出报告](online-docs/02-从查询到排程报告的八个实战场景.md#scene6) | 如何选择基准，复核指标并生成 Excel 和 PDF？ |
| [07　断网、重启、超时与重复点击](online-docs/02-从查询到排程报告的八个实战场景.md#scene7) | 哪些任务可以恢复，如何避免重复写入？ |
| [08　排查迟迟未返回的结果](online-docs/02-从查询到排程报告的八个实战场景.md#scene8) | 管理员如何定位排程卡在哪一步？ |

## 文档中心

[浏览全部公开文档](online-docs/) · [从八个业务场景开始](online-docs/02-从查询到排程报告的八个实战场景.md)

| 主题 | 指南 |
| --- | --- |
| 安装与部署 | [本机安装与 Docker Compose](online-docs/01-本地安装与部署.md) |
| 排程计算 | [输入数据](online-docs/03-排程需要哪些基础数据.md) · [策略手算](online-docs/04-三种排程策略怎么算.md) · [校验与测试](online-docs/06-如何检查排程结果.md) |
| 访问控制 | [角色分配](online-docs/07-添加成员与分配角色.md) · [工作空间](online-docs/08-不同工作空间如何隔离数据.md) · [工具授权](online-docs/09-谁能调用工具和确认修改.md) |
| 审计与运维 | [操作审计](online-docs/10-如何查看操作记录.md) · [运行监控](online-docs/16-如何查看系统运行状态.md) · [压测与回归](online-docs/18-如何做性能测试.md) |
| 故障处理 | [Worker 恢复](online-docs/19-断线和后台进程重启后如何恢复.md) · [外部结果核查](online-docs/15-如何排查外部排程无响应.md) · [加密备份](online-docs/20-如何备份数据库.md) · [隔离恢复](online-docs/21-如何恢复数据库.md) |

## 许可证

ForgePilot 采用 [MIT License](LICENSE)。
