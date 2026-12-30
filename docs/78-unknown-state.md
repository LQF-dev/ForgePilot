# 78 · 为什么作业是 unknown，任务还是 running？

先看一个例子。小林勾选三种排程策略，需求优先和均衡生产已经完成，优先级优先却在外部调用时断了连接。目前有两个结果，还有一个没有核实。此时不能说全部失败，也不能直接把两份结果作为最终结果交给用户。

## 1. 把业务进度和单个策略分开

| 层级 | 存储位置 | 例子 | 回答的问题 |
|---|---|---|---|
| Stage | planning_task.stage | input_selection | 用户目前处在哪个业务阶段 |
| Status | planning_task.status | running | 整个任务是否还在处理 |
| State | planning_task.state | pending.operation_id、generation、input_id | 等的是哪一轮、哪份输入 |
| 作业状态 | planning_job.status | unknown | 某个策略是否已取得可归并的结论 |
| 外部回执 | planning_job.remote_state | submitting、pending、unknown | 最近一次掌握了什么证据 |

原来的四个 Stage 保持不变，参见 [models.py](../backend/app/planning/models.py)。首次生成时停在输入选择阶段，重新生成时可能停在方案比较阶段。每次回查都只更新作业，不会反复增加业务任务的 revision。

## 2. 读懂一次状态变化

```text
queued → running → unknown
                     ├─ 超时、404、编号不符 → 保持 unknown
                     ├─ pending → 已受理，继续 GET
                     ├─ succeeded + 明细 → succeeded → 等待归并校验
                     ├─ failed → failed → 等待归并
                     ├─ not_executed → retry 或达到上限后 failed
                     └─ 用户取消 → cancelled → 继续查询，只留痕
```

注意两个容易混淆的词。

- `pending` 表示外部已受理，最终结果还没到。作业仍为 unknown，页面会提示等待计算。
- `not_executed` 必须是权威的终局回执，代表旧键未执行且以后也不会执行。外部服务必须保证旧请求即使晚到也不会生效。普通 404 没有这个含义。

明确未执行且尝试次数未满 4 次时，允许约 2 秒后重新领取，新尝试使用新的外部键。原键和结果仍在审计中。领取还受原有 30 分钟期限约束。明确失败的作业按现有规则进入归并，不会因收到失败回执就自动重复提交。尚未核实的作业不参加普通超时重试。

## 3. 三种编号各管什么？

假设一次排程包含三个策略。同轮共用一个 `operation_id`，每个外部策略有独立的 `remote_key`。每次获取核查权时还会生成新的 `check_token`。

| 编号 | 何时变化 | 主要用途 |
|---|---|---|
| operation_id | 新一轮计算 | 防止上一轮结果混入本轮 |
| remote_key | 新的外部提交尝试 | POST 携带它，后续 GET 始终查原键 |
| check_token | 提交或领取一次核查时 | 只接受当前这次处理的回执，旧进程不能覆盖新结果 |

`check_token` 只在后端使用。界面显示的是方便双方核对的操作键。操作键本身不能替代访问权限。

## 4. 沿着代码打断点

1. [Store.save](../backend/app/planning/store.py) 保存任务并创建每个策略的作业。此时固定服务地址。相同空间、输入编号和重叠策略若已有未结束的外部作业，新一轮外部下发会被拒绝。该判断在空间锁内完成。
2. [jobs.claim](../backend/app/planning/jobs.py) 领取 queued 或 retry，增加 attempt，发放租约。它不会领取 unknown。
3. [dispatch.execute_job](../backend/app/planning/dispatch.py) 根据作业创建时保存的地址选择本地或外部计算。
4. [remote.prepare](../backend/app/planning/remote.py) 先用原租约和任务版本验证执行权，再保存外部键、核查令牌、下次检查时间，把状态切到 unknown 并清掉计算租约。该事务提交后才发送 POST，网络等待期间不占用这个数据库事务。
5. `exchange` 负责 HTTP。`finish` 核对操作键和当前核查令牌，锁定该行。若进程被另一个核查进程替代，旧回执不能再次写入。
6. `probe` 使用数据库时间和 `FOR UPDATE SKIP LOCKED` 领取到期记录。一个进程领取后把下一次可接管时间推迟约 30 秒，再释放连接发 GET。断电后新 Worker 到期即可继续。
7. `merge_ready` 等本轮作业都达到 succeeded 或 failed 才归并。外部服务返回的明细还要接受本地工作日、产线、产品、需求和产能校验。错误明细不能直接变成候选。归并使用任务版本和本轮操作编号再次校验。

## 5. 服务在哪一步停掉，会怎样？

| 中断位置 | 重启后行为 |
|---|---|
| 领取后、保存提交意图前 | 外部调用尚未开始，原租约超时后可按本地领取机制处理 |
| 已保存意图、尚未真正发送 | 只能按键查询。上游若一直无法给出明确结论，需要人工核查 |
| 上游已收到、响应丢失 | 按原键查询，禁止直接补发 |
| 回查中途停止 | 等核查占用时间到期后由新进程接管 |
| 结果已落库、尚未归并 | 从已保存的作业结果继续归并 |
| 用户已经取消 | 后续回执记入审计，取消状态保持不变，不生成候选 |

为什么保存意图后即使可能没发出去，也要查？数据库提交和外部 HTTP 无法在同一个本地事务中完成。仅凭本地记录无法判断网络另一端是否执行。这里优先避免重复下发，代价是某些异常需要人工参与。

## 6. 判断现在该看哪张表

有三条策略作业时，若两条 succeeded、一条 unknown，工作台显示 2 / 3。任务仍 running。最后一条成功且通过归并后，通常进入 plan_comparison + waiting。若它明确失败，其他有效结果可以继续进入比较。若全部没有有效候选，按原状态机失败流程处理。

下一章 [79 · 接口约定和异常排查](79-unknown-recovery.md)。
