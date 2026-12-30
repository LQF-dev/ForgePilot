# 79 · 外部排程一直没返回，怎样排查？

先读 [77 的演练](77-unknown-lab.md) 和 [78 的流转图](78-unknown-state.md)。本章解决两个问题。外部服务要提供什么接口？页面停在核查中时，计划员和管理员分别能做什么？

## 1. 可选引擎的接口契约

本项目定义了一套供外部求解器实现的 HTTP 约定，参考 [本机模拟实现](../backend/app/scheduling/demo_remote.py)。没有配置时继续使用本地求解器。接企业引擎前应先让对方确认以下字段和语义，不能把任意排程网址直接填进去。

| 配置 | 用途 |
|---|---|
| FORGEPILOT_SOLVER_URL | 服务根地址。远程使用 HTTPS，本机回环地址可用 HTTP。不要在地址中放密码、查询参数或令牌 |
| FORGEPILOT_SOLVER_TOKEN | 可选的 Bearer 凭证，只在后端使用，不存入作业表 |

API 和 Worker 应使用相同配置。开发版可通过项目 .env 或进程环境配置，Compose 也会传入上述变量。在容器中，127.0.0.1 指向容器自己。请只使用被授权接收生产数据的服务。每次外发包含月份、输入版本、策略、操作键和业务快照。模拟引擎仅用于本机测试。不要把真实凭证粘贴到聊天、工单或日志中。

### 提交

`POST /jobs` 携带 `Idempotency-Key` 请求头。JSON 请求体中 `key` 与请求头一致，`strategy` 取 demand_first、priority_first 或 balanced，`month` 例如 2027-01，`version` 为输入版本，`snapshot` 为冻结的四类生产数据。接收端应持久保存操作键，同键只能受理一次。请求不能依赖某个浏览器标签页的登录状态。

### 查询

`GET /jobs/{key}` 只读，必须查原键。收到成功 HTTP 响应后还要核对 JSON 的 key 和 status。例如以下两种响应代表两个不同时间点。

```json
{"key":"c1bd1947-bdf5-4b16-829c-465bd93709c7","status":"pending"}
```

```json
{
  "key":"c1bd1947-bdf5-4b16-829c-465bd93709c7",
  "status":"succeeded",
  "rows":[{"day":"2027-01-04","line":"L1","product":"A","quantity":120}]
}
```

示例只说明字段格式。结果行必须匹配具体输入。除上述两种状态，还支持 failed 和 not_executed。后者表示这次尝试确定没有执行，且旧键将被封存。若上游无法做出这项保证，禁止用未查到记录代替这个结论。

## 2. 根据页面提示决定下一步

1. **尚未确认结果**。记下任务编号、策略、操作键。初次没有明确结果后约 2 秒开始回查，后续间隔约 10、30、60、120 秒，第五次仍未解决时发出日志告警并转为每 300 秒检查。Worker 调度和请求耗时会让实际时间略有出入。
2. **已受理**。等待外部计算即可。核查次数是 GET 领取次数，和提交尝试次数分别计数。
3. **需人工核对**。将操作键交给负责该引擎的管理员，核查对方的受理记录、服务地址、认证和结果存储。排除故障后点击「立即核查」。该按钮只调整下一次 GET 的时间，不能手填成功、强制跳过校验或直接重发。
4. **已取消**。取消终止本地任务的推进，无法保证上游计算也已停止。核查仍在后台继续。取消后实时流可能已经结束，可刷新任务或查看审计记录。
5. **持续 404**。保持核查。管理员应恢复原键记录，或者由外部服务提供可以证明未执行且已封存的终局回执。没有证据时该作业会持续等待，避免重复执行。

已创建的作业绑定当时的地址。运行中换掉配置后，旧作业不会被转发到新服务。若错误地改了配置，先恢复原地址再重启。不要在数据库里手工将 unknown 改成 retry，也不要删掉核查记录。

## 3. 前后端如何配合

- [Planning.vue](../web/src/Planning.vue) 从任务进度和 SSE 读取作业状态。聊天里的 [ScheduleCard.vue](../web/src/ScheduleCard.vue) 也能显示核查中和人工处理提示。
- [router.py](../backend/app/planning/router.py) 的 `GET /api/v1/tasks/{tid}/jobs` 提供当前策略、操作键、检查次数和下次检查时间，不返回令牌、引擎地址或业务快照。
- `POST /api/v1/tasks/{tid}/checks/{key}` 要求任务写权限，并核对任务归属、工作空间和操作键。返回 queued 表示已安排检查。403 表示角色不足，404 表示任务不可访问，409 可能是已结束、正在查或下一次查询马上就会发生。
- 管理员进入 [操作审计](http://127.0.0.1:15173/#members)，选择排程类别。按任务编号看整轮，按操作键看单个策略。`task.remote.attention` 表示需要关注，`task.remote.late_succeeded` 表示取消后才收到成功回执。后续相同的长期等待状态会减少重复审计写入。

## 4. 用 SQL 验证

只在 ForgePilot 本机专用库 `127.0.0.1:55432/forgepilot` 中执行。替换真实空间和任务编号。用工作台演练的数据，自动脚本结束后会清理临时空间。

```sql
SELECT current_database(), current_user, inet_server_port();
SELECT version_num FROM alembic_version;

SELECT t.stage, t.status AS task_status, t.revision,
       j.strategy, j.status AS job_status, j.attempt, j.remote_key,
       j.remote_state, j.check_count, j.check_after
FROM planning_task t
JOIN planning_job j ON j.task_id = t.id
WHERE t.workspace_id = '你的空间编号' AND t.id = '你的任务编号'
ORDER BY j.task_revision DESC, j.ordinal;
```

重点看 attempt 和 check_count。一次提交、两次回查时，它们分别为 1 和 2。结束后 check_after 为空。若中间关闭浏览器，再打开看到相同操作键，说明数据保存在服务端。

## 5. 自动测试

在普通本地模式下运行，无需启动模拟引擎。

```powershell
Set-Location backend  # 从仓库根目录执行
uv run --locked --env-file ../.env pytest tests/test_remote.py -v
```

对照 [test_remote.py](../backend/tests/test_remote.py) 逐个看。测试使用真实 PostgreSQL 事务，模拟网络超时、404、错误操作键、取消后成功、五次未决、明确未执行和格式异常。另有 [独立 HTTP 演练脚本](../backend/tests/lesson_remote.py)，用于验证前后两个新进程能接着同一个外部键查结果。

[0013 迁移](../backend/migrations/versions/0013_reconcile.py) 为策略作业增加核查字段和到期索引。仍有待核查或未完成外部作业时会阻止降级，防止丢失外部受理线索。
