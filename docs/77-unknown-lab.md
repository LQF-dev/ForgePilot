# 77 · 请求超时了，为什么不能马上再算一次？

先想象你在窗口递交了一张排程单。工作人员收走了单子，打印回执时机器坏了。你知道自己没拿到回执，但还不知道对方有没有开始工作。再递一张，可能让同一批订单计算两次。

当外部求解受理情况不明时，保留本次尝试并限制重复下发。ForgePilot 用专用 PostgreSQL 保存原操作键，让 Worker 可以恢复查询。

## 先分清两种计算

| 模式 | 谁计算 | 联系中断后怎么办 |
|---|---|---|
| 默认本地 | ForgePilot 启动的计算子进程 | 纯计算按原租约和重试机制恢复 |
| 可选外部 | 配置的 HTTP 排程服务 | 已记录提交意图的作业进入 unknown，先按原键查结果 |

本功能针对异步排程策略。模型聊天、报告渲染和直接预览继续沿用各自的机制。平常打开工作台看不到核查提示是正常现象。没有配置外部服务时，不会把需求、产能、日历或优先级发给外部求解器。

## 第一次学习，推荐先跑自动演练

演练会创建临时空间，模拟一个外部引擎并计算真实的演示排程。使用本机 18963 端口和 ForgePilot 的专用 PostgreSQL。无需外部密钥，无需改动 .env。请选在没有其他人用开发服务的时候运行，先停掉开发 Worker，避免它抢走演练作业。服务原本已停可以跳过第二行。

```powershell
# 在 ForgePilot 仓库根目录执行
python scripts/dev.py --stop
.\scripts\postgres.ps1 start
Set-Location backend
$env:PYTHONPATH=(Get-Location).Path
uv run --locked --env-file ../.env python -u tests/lesson_remote.py
```

观察以下输出。实际操作键每次都不同。

```text
POST /jobs                  503
GET  /jobs/同一个操作键     404
1 unknown 1
GET  /jobs/同一个操作键     200
2 succeeded 2
PASS F07: 1 POST, 2 lookups in fresh processes, 1 merge
```

1. 第一次 POST 时模拟服务其实已经算完了。它保存结果，故意返回 503。ForgePilot 还不能确定是否受理。
2. 新进程第一次 GET 返回 404。可能只是查询端还没有同步到结果。数据库中的作业保持 unknown，发起次数仍为 1。
3. 演练还会尝试用相同输入另建任务并生成计划，预期收到 409，避免绕开当前核查。
4. 人工请求一次立即核查。另一个全新的 Python 进程读取同一条数据库记录，第二次 GET 取得结果，操作键仍然相同。
5. 作业变成 succeeded。服务重新校验明细并归并到候选方案。再调用一次归并不会多生成一版。

脚本结束后会关闭模拟服务、清理演练账号和临时数据。回到项目目录运行 `python scripts/dev.py` 恢复日常服务。如果要看页面，接着做下一节。

## 第二次学习，在工作台亲眼看一次

仅在本地演示环境使用。请确认没有其他成员正在提交排程。以下配置会让这次启动的服务把所有新异步排程交给本机模拟引擎。操作前先停止原开发服务，保留 PostgreSQL。

**终端 A** 启动模拟引擎。整个演练期间保持它运行。

```powershell
Set-Location backend  # 从仓库根目录执行
uv run --locked --env-file ../.env python -m uvicorn app.scheduling.demo_remote:app --host 127.0.0.1 --port 18963
```

**终端 B** 只为这个终端设置临时地址。项目 .env 中不要同时设置同名变量或真实求解器令牌，开发脚本会读取文件里的同名配置。

```powershell
# 在 ForgePilot 仓库根目录执行
$env:FORGEPILOT_SOLVER_URL="http://127.0.0.1:18963"
python scripts/dev.py
```

1. 打开 [排程工作台](http://127.0.0.1:15173/#planning)，用计划员账号新建 2027 年 1 月任务，先只选择需求优先。
2. 点击生成，观察「外部结果核查中」、操作键、核查次数和下次核查时间。第一次约 2 秒后回查，查不到再等约 10 秒。
3. 点「立即核查」只会提前查询。同一策略在终端 A 应只出现一条 POST。若三种策略全选，会有三个独立作业，每种各一次 POST。
4. 看到候选后仍需本人核对、选择和确认。外部服务无权替你确认正式计划。
5. 等全部核查结束后，在另一个项目终端运行 `python scripts/dev.py --stop`。在终端 A 按 Ctrl+C 关闭模拟引擎。在终端 B 执行以下命令恢复默认模式。

```powershell
Remove-Item Env:FORGEPILOT_SOLVER_URL
python scripts/dev.py
```

模拟引擎将结果保存在内存里。可以重启 ForgePilot 验证恢复，但演练结果取回前关闭模拟引擎会丢失它保存的回执。持续 404 不会自动触发重发。请勿把这个教学服务用于生产。

下一章 [78 · 状态流转与防重复下发](78-unknown-state.md)。
