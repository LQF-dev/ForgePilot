# 38　怎样证明排出来的计划可以执行

假设某个算法说「完成 700 件，产能利用率 100%」。你只看这个数字，能发现它把 1 月 4 日的 L1 排了 220 件，5 日只排 180 件吗？两天加起来仍然是 400 件，但第一天已经超产。

所以引擎会从生产明细重新算一遍。先按[第 36 章](36-scheduling-inputs.md)跑通示例，再用这一章的方法验证它。

## 1　认识一次完整调用

```text
四张业务表
  → inputs.freeze        检查输入，生成固定快照
  → engine.schedule      核对算法版本和策略名
  → strategies           每种策略分别生成明细
  → validation.validate  从明细重算硬约束和指标
  → engine.schedule      剔除不合规结果，合并相同候选
```

输入校验和结果校验分别处理两个问题。第一层检查「资料是否齐全可信」，例如 1 月 6 日没有日历记录。第二层检查「实际排法能否执行」，例如 6 日明明确认休息，算法却在当天排了生产。

## 2　从一行明细开始累加

打开 [validation.py](../backend/app/scheduling/validation.py)。一条 `Allocation` 有四项，依次是日期、产线、产品、数量。独立校验器只使用输入快照和这些明细，不读取策略内部的剩余量。

拿下面三行逐行推演。

|读入顺序|明细|当前日期产线用量|产品累计量|判断|
|---|---|---|---|---|
|1|4 日 L1 做 A 150|4 日 L1 用 150|A 150|通过|
|2|4 日 L1 做 B 50|4 日 L1 用 200|B 50|通过|
|3|5 日 L1 做 A 150|5 日 L1 用 150|A 300|通过|

把第二行的 50 改成 51，4 日 L1 用量变成 201，立即报错。恢复 50，再把第三行改成 151，5 日 L1 仍没超日产能，但 A 的月产量变成 301，同样报错。

|校验项|拦住的错误|
|---|---|
|数量是非负整数|负数、0.5、布尔值 true|
|日期在本月工作日内|跨月或休息日生产|
|产线和产品存在且兼容|不存在的 L9，或 L1 做 C|
|日期、产线、产品组成唯一键|同一天同一条线重复出现 A 明细|
|逐日产线用量|单行未超限，混产合计超过日产能|
|产品整月累计量|同一产品分散在多条线上，加起来超过需求|

校验失败时，该策略的原因记录在 `rejected`，合法策略仍可返回。如果所有策略都失败，候选列表为空，并提示所有策略未通过校验。

## 3　读懂结果中的每个数字

[engine.py](../backend/app/scheduling/engine.py) 返回的 Preview 包含月份、输入版本、算法版本、总需求、总容量、工作日数量和候选列表。每个候选里有 `strategies`、`rows`、`metrics`，分别回答哪些策略得出这个方案、每天怎么做、最终表现如何。

|指标|v1 需求优先的计算|
|---|---|
|produced 实际产量|350 + 350 = 700|
|shortage 总缺口|800 − 700 = 100|
|fulfillment_pct 满足率|700 ÷ 800 × 100 = 87.5%|
|utilization_pct 利用率|700 ÷ 700 × 100 = 100%|
|daily 每日总量|4 日 350，5 日 350|
|spread 极差|350 − 350 = 0|
|quantities 产品产量|A 300、B 200、C 200|
|gaps 产品缺口|A 0、B 100、C 0|
|reasons 缺口说明|B 缺 100 件，可用产线 L1、L2 的容量已用完|

分母是零时对应百分比为 `null`，读作「不适用」。总需求为零或无可排产能时，查看 `message` 和 `empty_metrics`，不要直接访问第一条候选。

## 4　在 ForgePilot 中按真实版本试算

只读接口为 `POST /api/v1/scheduling/preview`。它沿用当前登录账号的工作空间。无需手填工作空间 ID，也无需传数据库密码。操作前先登录[基础数据页面](http://127.0.0.1:15173/#inputs)，选择 2027 年 1 月，记下要查看的月度版本号。

打开 F12 的「控制台」，理解下面每行的作用后，在当前 ForgePilot 页面执行。示例取 v1。改成 2 之前请确认该账号确实存在 v2。

```javascript
const response = await fetch("/api/v1/scheduling/preview", {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-ForgePilot": "web" },
  body: JSON.stringify({
    month: "2027-01",
    input_version: 1,
    algorithm_version: "1.0",
    strategies: ["demand_first", "priority_first", "balanced"]
  })
})
const preview = await response.json()
console.log(response.status, preview)
console.table(preview.candidates?.map(c => ({
  策略: c.strategies.join(" + "),
  总产量: c.metrics.produced,
  缺口: c.metrics.shortage,
  满足率: c.metrics.fulfillment_pct,
  极差: c.metrics.spread
})))
```

看明细时再执行 `console.table(preview.candidates?.[0]?.rows)`。请求体省略 strategies 时默认跑三种策略。只想看优先级策略，传 `["priority_first"]` 即可。

- HTTP 200 表示试算请求处理完毕。也要看 message、rejected 和 candidates，确认是否确实有可用结果。
- 401 表示需要登录，403 请检查请求标识，404 请核对月份和版本，422 查看 detail 中的具体原因。
- `input_version` 表示基础数据的版本，`algorithm_version` 表示计算规则版本，目前为 1.0。开发阶段 4.1 沿用数据库结构 0005。这三个版本用途各不相同。

在 [router.py](../backend/app/scheduling/router.py) 中，服务端先认证账号，在同一个只读事务里取数据。[read_version](../backend/app/inputs/versions.py) 优先取指定月份已保存的快照。第一次修改之前，v1 可能还没有单独存档，此时直接读取当前四张表。若当前已有更高版本，找不到旧快照会报错，不会偷偷改用最新版。

读完即结束数据库事务，后续计算在内存中完成。试算不保存正式计划，不推进任务状态，也不会新增基础数据版本。阶段 4.1 还没有计划工作台和聊天排产入口。

## 5　亲手运行测试

先启动 ForgePilot 独立 PostgreSQL。API 测试使用项目的 demo 环境和临时工作空间。保持原有 .env 配置，不要指向其他项目的数据库。

```powershell
# 在 ForgePilot 仓库根目录执行
./scripts/postgres.ps1 start
Set-Location backend
uv run --locked --env-file ../.env pytest tests/test_scheduling.py tests/test_scheduling_api.py -q
```

想逐个观察用例，可以在 backend 目录运行以下命令。

```powershell
uv run --locked --env-file ../.env pytest tests/test_scheduling.py -k "v1_exact or reservation or balance" -v
uv run --locked --env-file ../.env pytest tests/test_scheduling.py -k independent_checks -v
```

建议按下表阅读[引擎测试](../backend/tests/test_scheduling.py)和[真实版本接口测试](../backend/tests/test_scheduling_api.py)。

|测试函数|动手观察|
|---|---|
|test_v1_exact_daily_allocations|逐条核对日期、产线、产品和数量，避免总数对了但分配错了|
|test_v2_merged|提高 L1 能力后，三种策略明细相同，只呈现一份|
|test_balance_one_line|手工传入 200、0，检查是否调整为 100、100|
|test_balance_rotates_odd_remainders|观察全厂极差从 2 降到 0|
|test_independent_checks|直接传入伪造明细，观察每种错误的拒绝原因|
|test_reject_only_illegal_candidate|临时让一个策略输出 L1 做 C，检查其余合法候选仍可查看|
|test_many_small_cases_preserve_totals|用固定随机种子重复 100 组输入，核对产量守恒、缺口与均衡效果|
|test_snapshot_versions_and_isolation|在临时账号修改 L1 后，验证原版本结果不变，其他账号不能读取该账号的版本|

最后一个测试使用公共夹具，刻意将 A 需求设为 473，所以总需求是 973。看到这个数时，可以回到 [conftest.py](../backend/tests/conftest.py) 找到来源。这个差异也能帮你确认接口读取的确实是账号自己的数据。
