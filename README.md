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
  <a href="#技术亮点">技术亮点</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#场景实战">场景实战</a> ·
  <a href="docs/86-release.md">部署指南</a> ·
  <a href="#文档中心">文档中心</a>
</p>

ForgePilot 是专注于生产计划与排程的开源工业 AI Agent。**业务流程取自真实制造场景，经过简化后用虚构的单厂数据演示。** 计划员可以用自然语言查需求、调产能、比较交付缺口，并将确认后的月度计划和每日排产明细导出为报告。

**设计优先级是生产任务的稳定执行。** ForgePilot 将自动操作限定在业务白名单内，优先用规则识别意图，按需调用模型。排程引擎负责计算，状态机校验每一步，计划员掌握最终确认权。

## 技术亮点

| 设计 | 在生产业务中如何工作 |
| --- | --- |
| **[业务状态机](backend/app/planning/models.py)** | 分开管理 4 个业务阶段和 6 种执行状态。每次操作校验当前状态和任务版本，保存快照与历史，防止跳过确认或用旧页面覆盖新计划。 |
| **[结构化查询上下文](backend/app/query_context.py)** | 连续问数从上一轮成功的工具事件提取指标、月份和对象，不依赖聊天原文。追问时重新校验权限、读取业务数据，指代不清时先请用户选择。 |
| **[多模型适配](backend/app/model_settings.py)** | 支持 OpenAI、DeepSeek、Gemini 和 Anthropic。离线演示可通过本地规则完成示例查询、页面操作和排程，无需配置模型密钥。 |
| **[智能问数与界面操作](backend/app/navigation.py)** | 在业务页查询数据、筛选产线、定位记录、打开编辑窗口。浏览器回传执行结果，数据变更先展示差异，等待人工确认。 |
| **[意图识别与操作白名单](backend/app/command_router.py)** | 本地规则优先。逐页定义允许的动作、筛选条件和可修改字段。命中规则的查询和页面指令直接执行，仅在需要语义理解、生成提议或分析时调用 LLM。 |
| **[主控与专业模块协作](backend/app/providers.py)** | 主控入口（Super Agent 角色）识别意图，将任务交给查询工具、页面执行器、排程助手或报告助手。排程与报告通过任务状态和快照衔接。 |
| **[断流与任务恢复](docs/93-worker-recovery.md)** | 浏览器断线后按事件序号续读。Worker 上报心跳，执行线程续租，协调线程回收过期作业、归并结果。失效租约无法写回旧结果。 |
| **[运行监控与 Token 计量](backend/app/monitoring.py)** | 对请求、工具和模型调用埋点，追踪排队、首字响应、排程耗时及失败情况。按提供商返回的用量记录输入、输出和总 Token 数。 |

![排程工作台中三种策略生成两套方案，两套方案均排产 700 件，交付缺口分别落在产品 B 和 C](docs/assets/planning/compare.png)

## 产能差 100 件，应该怎么排？

以项目内置的 2027 年 1 月数据为例。工厂有两条产线、两个工作日，三个产品共需交付 800 件。产品 A 只能在 L1 生产，C 只能在 L2 生产，优先级最高的 B 可以使用任一条线。

> **计划员**　帮我生成 2027 年 1 月的生产计划。

核对输入并启动排程后，三种策略算出了两套不同的方案。两套方案都排满了 700 件产能。选择方案 A，产品 B 缺 100 件。选择方案 B，可以优先交付 B，但产品 C 会缺 100 件。

> **计划员**　把 L1 日产能从 200 件提高到 250 件，重新试算。

**私有试算保留原有生产数据。** L1 每天多生产 50 件，两个工作日正好补足 100 件。以原方案 B 为基准，结果如下。

| 指标 | 原方案 B | 提产后试算 | 变化 |
| --- | ---: | ---: | ---: |
| 月度需求 | 800 件 | 800 件 | 不变 |
| 可用产能 | 700 件 | 800 件 | +100 件 |
| 已排数量 | 700 件 | 800 件 | +100 件 |
| 产品 C 交付缺口 | 100 件 | 0 件 | −100 件 |
| 需求满足率 | 87.5% | 100% | +12.5 个百分点 |

可以停在这里，导出试算报告供评审。要落地新方案，需先确认并保存产能变更，用生效数据重新排程，再选择候选方案并确认写入正式计划。生成对比报告时，选用**提产前**的方案作为基准。

<details>
<summary>查看工作台操作动图 · 创建任务、对比方案、核对未满足需求</summary>

![计划员选择三种策略，比较排程结果，并在写入前核对原方案 B 的 100 件缺口](docs/assets/planning/workflow.gif)

</details>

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

## 核心能力

### 按业务目标比较排程策略

以月为计划周期，按日分配产量。引擎并发计算所选策略，将排产明细相同的结果合并为一个候选方案，并保留对应的策略名称。

| 策略 | 计算方式 | 适用场景 |
| --- | --- | --- |
| 需求优先 | 先排可用产线少的产品，再按需求量排序 | 减少因产线限制导致的未满足需求 |
| 优先级优先 | 按产品优先级分配可用产能 | 优先保障关键产品交付 |
| 均衡生产 | 保留需求优先的月度分配，调整各工作日的产量 | 减少同一产线的日产量波动 |

这些策略采用启发式规则，不保证全局最优。可通过[排程策略详解](docs/37-scheduling-strategies.md)逐步复核计算过程。

### 支持的功能

| 模块 | 当前能力 |
| --- | --- |
| 对话与工具调用 | 多轮追问、歧义澄清、模型切换、离线规则、SSE 流式响应、工具参数与结果查看 |
| 生产数据 | 按月维护生产需求、产线能力、工作日历和产品优先级，查看历史版本 |
| 页面操作 | 感知当前页面与选中记录，跳转、筛选、定位并接收浏览器执行回执 |
| 数据变更 | 为单条已有记录生成修改草稿，展示差异，人工确认后保存 |
| 排程工作台 | 输入快照、策略并发计算、进度跟踪、私有试算、重算与正式计划确认 |
| 报告中心 | 交付缺口分析、版本对比、AI 摘要与证据复核、Excel 和 PDF 导出、失败步骤单独重试 |
| 权限与审计 | 基于角色的访问控制、工作空间隔离、工具授权、操作记录与链路追踪 |
| 运行保障 | Worker 租约与心跳、任务恢复、幂等校验、版本冲突检测、外部执行结果核查、监控与备份恢复 |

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

### 连续问数如何保持上下文

> 查询 2027 年 1 月产品 A 的需求量 → 那产品 B 呢？ → 它的优先级呢？

| 用户追问 | 从上轮工具事件继承 | 本轮重新查询 |
| --- | --- | --- |
| 那产品 B 呢？ | 2027 年 1 月、需求量 | 产品 B 的需求量 |
| 它的优先级呢？ | 2027 年 1 月、产品 B | 产品 B 的优先级 |

[查询路由](backend/app/query_router.py)只在同一会话、页面上下文一致且前一轮完成未超过 30 分钟时沿用结构化条件。若上轮同时查了 A 和 B，助手会先让用户选定产品。普通模型问答可单独使用受限的聊天历史。

### 生产运行与异常处理

| 现场问题 | 系统如何处理 |
| --- | --- |
| 浏览器断网，回答只显示了一半 | [SSE 接口](backend/app/chat.py)依据 `Last-Event-ID` 和客户端游标续读已保存事件。连接彻底关闭时，[前端](web/src/App.vue)尝试重新加载会话并订阅活动轮次。 |
| 生成回答时 Worker 退出 | 保留已生成的内容，超时后标记失败并返回结束事件。事件续读可以补齐已保存的片段，无法恢复已经中断的上游模型生成。 |
| 排程执行线程失联 | [Worker](backend/app/worker.py)每 5 秒上报进程心跳。三个排程执行线程分别领取作业并续租，协调线程回收[过期的 60 秒租约](backend/app/planning/jobs.py)，按重试规则处理作业并归并结果。 |
| 重复点击或外部引擎超时 | 用幂等键识别重复提交。外部执行结果未知时保留原操作键，先[核查执行结果](docs/79-unknown-recovery.md)，避免重复下发。 |

### 如何定位一次慢请求

在「成员与权限 → 运行监控」查看工作空间的 HTTP 请求、聊天排队、首字响应和排程耗时的 P95，再结合队列积压、租约过期和工具失败记录缩小范围。通过[调用埋点](backend/app/spans.py)查看模型提供商、模型名、耗时、结果和 Token 用量。监控同时统计有用量数据的聊天轮次，便于识别缺失计量的情况。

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
