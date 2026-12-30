# 93 · Worker 进程恢复、聊天 SSE 与排程作业续租

[进程结构](#roles) · [心跳和重启](#process) · [聊天中断](#chat) · [三个执行线程如何领取作业](#claim) · [协调线程做什么](#coordinator) · [故障实例](#examples) · [查库排障](#diagnosis)

排程页面一直显示「计算中」，先问三个问题。**Worker 还在上报心跳吗？这条作业有人领吗？领到后，执行权还有效吗？** 三个问题要看不同的记录。

| 想确认的事情 | 看哪里 | 谁负责 |
|---|---|---|
| 整个后台服务最近有响应吗？ | `worker_heartbeat.seen_at` | Worker 进程里的心跳线程上报，API 读取 |
| 聊天为什么还在等？ | `chat_turn.status、updated_at` 和 `turn_event` | API 的聊天 SSE 检查当前轮次，Worker 也清理超时生成 |
| 哪个线程领到哪条策略作业？ | `planning_job.status、owner、attempt、started_at` | 三个排程执行线程各自调用 `claim(owner)` |
| 这次领取还能提交结果吗？ | `lease_token、lease_until` 和任务版本、执行时限 | 执行线程续租，数据库校验写入条件 |
| 谁处理过期作业、谁合并策略结果？ | `planning_job` 和 `planning_outbox` | 一个独立的排程协调线程调用 `sweep()` 和 `merge_ready()` |

**没有一条线程专门逐个询问三个执行线程是否领到 Job。** 领取结果直接写入数据库。协调线程检查作业状态，即使执行线程已经退出，也能根据数据库中的租约决定如何处理。

<a id="roles"></a>

## 1. 一个 Worker 进程里有哪些线程？

下面是 [worker.py 的启动入口](../backend/app/worker.py) 创建的常驻执行单元。这里的 Job 指一条可被领取的作业，例如一次排程中的「需求优先」策略。

```text
进程外
├─ Docker 或 scripts/dev.py          发现进程退出，负责重新启动
└─ API 进程                          读取心跳、处理请求、推送 SSE

Worker 进程（python -m app.worker）
├─ 主线程 run_one()                  领取聊天轮次并生成回答
├─ 心跳线程 pulse()                  定期更新 worker_heartbeat
├─ 排程协调线程 work()               回收过期作业、合并本轮结果
├─ 排程执行线程 work(owner=…/0)      领取一条作业并执行
├─ 排程执行线程 work(owner=…/1)      同上
├─ 排程执行线程 work(owner=…/2)      同上
├─ 外部核查线程 monitor()            核查外部求解器的请求结果
├─ 报告协调线程 report_work()        回收过期步骤、合并报告结果
└─ 两个报告执行线程 report_work(owner=…/report/0、…/report/1)
```

最容易混淆的是同一个 [dispatch.work()](../backend/app/planning/dispatch.py#L146) 启动了四次。**传入 `owner` 的三个线程负责执行，不传 `owner` 的一个线程负责协调。** 另外的 [remote.monitor()](../backend/app/planning/remote.py#L224) 只负责外部请求核查。它不会检查本地三个线程的存活。

进程退出时，这些线程一起停止。若只有一个执行线程退出，其他线程和进程心跳可能仍正常，剩余线程仍能领取作业。当前协调线程不会补建死亡的执行线程。

<a id="process"></a>

## 2. 整个进程退出后，谁发现，谁重启？

Worker 启动时先执行一次 `heartbeat()`，再启动各执行线程。之后 `pulse()` 每轮先等 5 秒，再更新同一条 `name='default'` 记录。即使当前没有任务，心跳仍会更新。

[worker_health.py](../backend/app/worker_health.py) 按数据库时间计算距上次心跳的间隔。

| 心跳间隔 | API 状态 | 页面和提交行为 |
|---|---|---|
| 小于 20 秒 | `online` | 服务在线，具体作业仍需单独判断 |
| 20 秒至不足 60 秒 | `suspected` | 运行监控提示心跳异常，业务页面暂时等待 |
| 达到 60 秒 | `offline` | 提示服务中断，后端拒绝新聊天和需要 Worker 的新作业，仍可查看历史 |
| 从未写入心跳 | 先 `unknown`，后 `offline` | API 模块启动后有 60 秒宽限期。已有过期心跳时不会重置计时 |

查库失败时，健康接口返回 503，页面显示暂时无法确认服务状态。不能凭一次网络失败就结束用户的聊天。当前多个 Worker 实例会共用 `default`，因此这条心跳不能识别某个具体实例死亡。

**重启与超时判断彼此独立。** [本地启动器](../scripts/dev.py) 发现 Worker 子进程退出后保留 API 和 Web，依次等待 1、2、4 秒再尝试启动，最长等待 30 秒。稳定运行 60 秒后重置退避。容器部署由 [Compose](../compose.yaml) 的 `restart: unless-stopped` 负责。两者都不必等满 60 秒，SSE 也不会启动 Worker。进程仍在但内部卡死时，退出重启策略未必生效。

新进程启动后先更新心跳。若与上次心跳间隔达到 60 秒，[mark_alive()](../backend/app/worker.py#L22) 会尝试为仍有活动作业的排程和报告写入 `task.worker_resumed` 或 `report.worker_resumed`，记录间隔毫秒数。可在[运行时间线](../backend/app/timeline.py)查看。该记录说明心跳恢复，具体作业可能还在等待旧租约到期。

<a id="chat"></a>

## 3. 聊天 SSE 发现进程离线后做什么？

浏览器连接的是 API。即使 Worker 已退出，API 仍可能每约 10 秒发送一次 SSE 保活注释。**浏览器和 API 之间的连接正常，不代表模型还在输出。**

有两项检查都约为 10 秒，作用不同。

- [前端共享健康检查](../web/src/workerHealth.ts) 在工作区可见时请求 `GET /api/health/worker`，更新横幅和按钮。它不修改聊天记录。
- [聊天 SSE 接口](../backend/app/chat.py#L297) 在建立连接时立即检查，之后约每 10 秒检查当前订阅的聊天轮次。它可以在 API 进程内完成失败处理，无须等待 Worker 重启。

```mermaid
sequenceDiagram
    participant B as 浏览器
    participant A as API 聊天 SSE
    participant D as PostgreSQL
    participant W as Worker
    W->>D: 更新进程心跳，保存回答片段
    A-->>B: 推送 delta
    Note over W: 整个进程退出
    A->>D: 读取最后心跳与当前聊天更新时间
    alt 心跳和聊天均至少 60 秒未更新
        A->>D: 锁定仍活动的聊天，复核心跳
        A->>D: 同一事务保存 failed、错误原因和 turn.done
        D-->>A: 提交成功，按事件序号读取
        A-->>B: 推送剩余片段和 turn.done
        B->>B: 显示失败原因，结束本轮等待
    else 暂未满足条件
        A-->>B: 保持订阅，继续检查
    end
```

### 两条超时规则为什么都要保留？

| 场景 | 触发条件 | 处理方 |
|---|---|---|
| Worker 持续离线 | `queued` 或 `streaming`，进程心跳和本轮 `updated_at` **都**至少 60 秒未更新 | API 的聊天 SSE |
| Worker 已快速重启，原来的回答仍未继续 | `streaming` 超过 4 分钟无更新 | API 的聊天 SSE 或 [generation.claim()](../backend/app/generation.py#L21) |

例如 10:00:00 最后一次心跳，10:00:08 最后一个回答片段。10:01:00 时聊天只停了 52 秒，尚不满足条件。最早在 10:01:08 之后的下一次检查才可能结束。若 10:00:30 就重启成功，旧模型流不会自动续接，原来的 `streaming` 轮次由 4 分钟规则兜底。仍在 `queued` 的轮次则可以由恢复后的 Worker 正常领取。

[expire_turns()](../backend/app/turn_timeout.py) 对符合条件的记录加行锁，跳过已被锁定的行。离线分支会再读一次心跳。已完成或已取消的轮次不会改写。失败时保留已有回答，停止关联的多步计划，写入失败原因和有序结束事件。多个浏览器可以读到同一个结束事件，数据库只结束一次。

[前端收到 turn.done](../web/src/api.ts) 后关闭本轮订阅。重新打开会话时，历史记录仍有部分回答和失败原因。服务恢复后，点击[重新生成](../web/src/App.vue)会确认当前上下文，再创建新一轮，旧失败记录保留。

**如果浏览器也关闭了**，这条 SSE 检查就停止。重新打开仍有活动轮次的会话时会立即补查，计时沿用数据库时间。若期间 Worker 已重启，仍按当时的真实状态处理。没有订阅且 Worker 一直离线时，数据库不会自行执行超时 SQL。

<a id="claim"></a>

## 4. 三个排程执行线程怎样知道自己领到了 Job？

假设一次排程操作 `O1` 选择三个策略。系统为它创建三条 `planning_job` 记录。下表仅为某次领取结果的示意，线程编号和策略没有固定绑定。

| 策略 | `status` | `owner` | `attempt` | 含义 |
|---|---|---|---:|---|
| 需求优先 | `running` | `W1/0` | 1 | 0 号线程已领取 |
| 优先级优先 | `running` | `W1/2` | 1 | 2 号线程已领取 |
| 均衡 | `queued` | 空 | 0 | 尚未领取，1 号线程可能正在执行另一任务 |

[claim(owner)](../backend/app/planning/jobs.py#L21) 在一个短事务中完成三步。

1. 找到一条已到执行时间的 `queued` 或 `retry` 作业，校验任务版本和当前操作编号。使用 `FOR UPDATE SKIP LOCKED` 跳过其他执行线程正在领取的行。
2. 将该行更新为 `running`，写入 `owner`，增加 `attempt`，生成新的 `lease_token`，并记录开始时间、作业心跳和 60 秒租约。
3. `RETURNING` 返回这条作业。**事务成功提交并返回作业后，线程才开始执行。** 没拿到记录时返回 `None`，空闲约 0.5 秒后再尝试。

线程可能连续执行多条作业，也可能一条都没领到。三个执行线程代表最多三个本地排程执行槽。一个操作只选一个策略时，只需一条作业完成。若其中一个线程退出，剩余两个也可以先后执行完三条作业。

### 领取成功后由谁续租？

[本地排程执行线程](../backend/app/planning/dispatch.py#L21) 启动求解子进程，等待输出。每次等待 15 秒仍未完成，就由**同一个执行线程**调用 [renew(job)](../backend/app/planning/jobs.py#L59)，把租约延长到数据库当前时间之后 60 秒。

| 数据库时间 | 动作 | `heartbeat_at` | `lease_until` |
|---|---|---|---|
| 10:00:00 | 领取成功 | 10:00:00 | 10:01:00 |
| 10:00:15 | 第一次续租 | 10:00:15 | 10:01:15 |
| 10:00:30 | 第二次续租 | 10:00:30 | 10:01:30 |
| 10:00:32 | 执行线程退出 | 不再变化 | 仍为 10:01:30 |

即使进程心跳一直正常，10:01:30 这条作业的租约仍会到期。`renew()` 和 `settle()` 会核对本次领取凭证、版本、次数及有效时间。旧执行者即使晚到，也不能覆盖已被新线程接管的结果。持续续租只能证明执行权仍有效，不能证明算法产出了新结果，单次执行还有 5 分钟上限。

<a id="coordinator"></a>

## 5. 额外那条排程协调线程到底检查什么？

[work(owner=None)](../backend/app/planning/dispatch.py#L146) 在循环中做两件事。它不分配作业，不替执行线程续租，也不等待三个线程分别返回确认。

| 方法 | 读什么 | 采取的动作 |
|---|---|---|
| [sweep()](../backend/app/planning/jobs.py#L129) | 作业状态、创建时间、开始时间、租约截止时间 | 回收过期作业，决定重试或失败 |
| [merge_ready()](../backend/app/planning/dispatch.py#L76) | 当前操作、任务版本、预期策略集合及各策略结果 | 等所有相关作业进入 `succeeded` 或 `failed`，校验后合并并更新业务任务 |

本地排程的回收规则如下。

- 已领取但租约到期，或本次运行达到 5 分钟，且总时限和次数仍允许时，改为 `retry`。第 1、2、3 次失败后分别等待 2、10、30 秒，再由任一空闲线程重新领取。
- 已经执行 4 次，或作业创建达到 30 分钟，符合回收条件时改为 `failed`。总时限也覆盖一直处于 `queued` 的作业。
- 已成功的策略结果保留。部分策略失败时，协调线程仍会检查其余结果能否形成有效候选。

**一直没人领的作业怎么发现？** 尚未领取的作业没有租约，不能用「租约过期」判断。运行监控查询发现就绪等待达到 30 秒会提示检查队列和并发槽，见 [monitoring.alerts()](../backend/app/monitoring.py#L90)。这个提示不触发重新派发。执行线程自己持续取队列里的作业。

<a id="examples"></a>

## 6. 对比两次故障，看看谁还能工作

沿用上面的例子，假设需求优先已成功，优先级优先正在运行，均衡还在排队。

| 观察点 | 只退出执行线程 W1/2 | 整个 Worker 进程退出 |
|---|---|---|
| 进程心跳 | 继续更新 | 停止更新 |
| 进行中的优先级作业 | 停止续租 | 停止续租 |
| 排队的均衡作业 | 其余线程可以领取 | 单实例下无人领取 |
| 协调线程 | 仍能回收过期作业 | 一起停止。过期时间到了也不会自动改状态 |
| 聊天 SSE | 进程离线条件不成立 | API 若还在运行，可按聊天超时规则结束本轮 |
| 恢复方式 | 其他线程重新领取可重试的作业 | 进程管理器重启 Worker，协调线程扫描并恢复处理 |

**重启早于租约到期**时也要等。例如 10:00:30 最后续租，10:00:32 进程退出，10:00:40 新进程启动。旧租约仍有效至 10:01:30。此时服务已在线，但该作业尚未接管。界面看到运行中作业心跳超过 30 秒未更新时会提示等待续租或接管，这条提示也不会修改数据库。

### 报告和外部求解器的区别

- **报告生成**有两个执行线程和一个协调线程。每个执行中的报告步骤另外启动 [pulse(job, stop)](../backend/app/reports/worker.py#L102) 线程，每 15 秒尝试续租至当前时间后 60 秒。`recover()` 处理租约到期或单次执行达到 5 分钟的步骤，最多执行 3 次。`merge()` 汇总报告结果。已完成的分析、PDF 或 Excel 不会因为其他步骤中断而全部重做。报告没有本地排程相同的 30 分钟总时限。
- **外部排程**在发送请求前由 [prepare()](../backend/app/planning/remote.py#L86) 清除本地租约并写入 `unknown`。外部服务可能已经收到请求。恢复后由 `monitor()` 核查原请求，不能仅凭本地进程离线就重新下发。

<a id="diagnosis"></a>

## 7. 排障时怎样查出“没领到”和“领了没续租”？

以下是只读查询。请在有权限的数据库中将 `:task_id` 和 `:operation_id` 绑定到同一次排程。只按任务编号查，可能把之前重算的作业混进来。

```sql
SELECT name, seen_at, now() - seen_at AS heartbeat_age
FROM worker_heartbeat
WHERE name = 'default';

SELECT strategy, status, owner, attempt, available_at, started_at,
       heartbeat_at, lease_until, error,
       status = 'running' AND lease_until <= now() AS lease_expired
FROM planning_job
WHERE task_id = :task_id AND operation_id = :operation_id
ORDER BY ordinal;
```

| 查到的现象 | 下一步看什么 |
|---|---|
| `queued` 且 `attempt=0` | 未领过。查 `available_at` 是否已到、执行槽是否都忙 |
| `retry` | 之前执行过，查退避时间和错误原因。旧 `owner` 可能仍保留 |
| `running` 且租约有效 | 已领取。结合最近心跳和开始时间看是否仍在等待求解 |
| `running` 且租约已过期 | 先看进程心跳，再看协调线程是否在执行 `sweep()` |
| 全部策略已结束，任务却一直运行 | 查 `merge_ready()`、当前版本、操作编号和待消费的 `planning_outbox` |
| `unknown` | 查外部请求核查记录，避免重复发送 |

对照测试可看 [聊天超时及心跳恢复审计](../backend/tests/test_worker_outage.py)、[排程领取与旧租约写回保护](../backend/tests/test_planning_jobs.py)、[报告步骤恢复](../backend/tests/test_report_jobs.py) 和 [外部结果核查](../backend/tests/test_remote.py)。完整业务示例见 [首次排程](我自己总结的/90-backend-scenarios.md#scene3)。
