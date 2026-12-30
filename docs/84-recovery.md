# 84 · 从一次无损演练学会灾难恢复

先记住三个动作。`verify` 检查备份包，`drill` 把数据真的装进临时数据库再销毁临时库，`restore` 把验证过的数据库留给空白机器使用。平时练习只做前两个。

## 练习 A，在目前的电脑上恢复一次

按 [83](83-backup.md) 做完备份后，保持 ForgePilot 正常运行。选定一个具体文件，避免误用别的时间点。

```powershell
Set-Location backend  # 从仓库根目录执行
$file = '..\.local\backups\20261224T021941Z-28d0f10511.fpb'
uv run --locked --env-file ../.env python -m app.recovery verify $file
uv run --locked --env-file ../.env python -m app.recovery drill $file
```

每条命令成功再执行下一条。失败时 PowerShell 的 `$LASTEXITCODE` 非零。演练期间可以在另一个终端观察 `.local/recovery/drill-随机编号`，正常结束后会清理。

| 观察值 | 本次实测 | 判断 |
|---|---|---|
| isolated_port | 55433 | 正常服务继续用 55432 |
| passed | true | 数据已经在隔离实例中回读成功 |
| pending | 五项都是 0 | 快照中没有未决工作 |
| release_checked | true | 额外演练了启用前处理 |
| seconds | 13.47 | 包含临时建库、迁移、导入、复核和关闭，未计入换机及人工验收 |

`passed=true` 且 `release_checked=false` 代表数据恢复通过，但有待人工核对的作业。请先做下一节的判断。

## 为什么一个还在运行的任务会挡住切换

假设 10:00 备份里有一笔排程等待提交，10:01 老机器已经发给外部系统，10:02 老机器坏了。恢复 10:00 的数据库后，外部系统仍然记得 10:01 的请求。直接再发一遍就可能重复执行。

1. 隔离旧主机，停止旧 API、Worker 和定时任务，确认不会在重启后自动写入。保存旧盘、日志和回执。
2. 对照备份时间和故障时间，核查这段时间新确认的计划、权限变动、报告下载、外部作业和计费记录。即使 pending 全为 0，快照之后的操作也要核实。
3. 记录任务号、外部幂等键、最后回执、是否执行以及谁批准恢复。无法确认时保持隔离。待处理数量指向不同层级，不能简单相加。例如 1 个排程任务可能对应 3 个策略作业。
4. 有未决项且核实完毕后，可在隔离库演练 `uv run --locked --env-file ../.env python -m app.recovery drill $file --resume-reviewed`。这个参数声明操作员已完成核对，程序无法替你查询所有外部系统。正式恢复默认会以 `PENDING_REVIEW_REQUIRED` 拦截未决项。

| 恢复前的状态 | 启用前的处理 |
|---|---|
| 浏览器已登录或已经预览待确认计划 | 不恢复登录会话，清除旧确认凭证，重新登录、复核并确认 |
| 聊天排队或流式生成中 | 标记失败，补发结束事件，由用户决定是否重问 |
| 本地排程或报告执行中 | 租约过期，由启动后的 Worker 按原有重试限制接管 |
| 外部排程等待提交、重试或运行中 | 标记失败 RESTORE_REVIEW，核对外部结果后再决定是否重试 |
| 外部结果未知或取消后仍需查证 | 清除旧查证租约，沿用原键和阶段 6.3 回查机制，关注明确未执行后的重试 |
| 非 demo 的分析步骤尚未完成 | 置为 RESTORE_REVIEW，避免自动重复调用付费模型 |

## 练习 B，仅在空白接替机上正式恢复

以下步骤适用于原主机故障、已隔离、有独立备份与密钥的情况。**不要在正在使用的项目上删除 pgdata 来模拟事故。** 旧库仍在或 55432 被占用都会触发 `LIVE_TARGET_EXISTS`。

1. 准备同版源码和锁文件，按项目 README 准备 Python、uv 和前端依赖。先别运行 dev.py 或 postgres.ps1 start，这些命令可能提前初始化空库。准备本机数据库程序和环境。

```powershell
# 在 ForgePilot 仓库根目录执行
python scripts/init_env.py
python scripts/install_pg.py
Set-Location backend
uv sync --locked
```

2. 核对新机 `.env` 的模式、连接信息和外部服务配置。新集群会用本机配置的数据库密码。用独立保管的旧密钥还原 `.local/recovery.key`，把选定的包放进 `.local/backups`。两者都在项目根目录下。先在新机重复练习 A。
3. 审批通过后执行下面命令。仅当存在已核实的未决工作且已演练相同参数时，在命令末尾加 `--resume-reviewed`。

```powershell
uv run --locked --env-file ../.env python -m app.recovery restore $file
```

4. 确认成功再启动数据库。服务暂时不开放，先做一次独立读取。

```powershell
Set-Location ..
.\scripts\postgres.ps1 start
Set-Location backend
uv run --locked --env-file ../.env python -m app.recovery check
```

5. 检查访问权限是否因时间回退而恢复了已撤销账号，回顾故障窗口的外部回执和需要补录的业务。确认允许 Worker 接管后，在隔离网络中启动项目。学习环境从项目根目录运行 `python scripts/dev.py`。重新登录，用一个月份核对当前计划、历史版本和审批记录，下载同一份 Excel 与 PDF，观察作业是否按预期结束。验收通过才切换入口。
6. 如果验收失败，保持入口关闭，停止新机写入，保存错误码和证据。选择更早的已验证备份，在另一空白目标重演。若新机已接收写入，先对账这些新增数据，再决定如何回切，避免两边同时写。

## 跟着代码走一遍

在 `backend/app/recovery.py` 中从 `restore` 开始阅读。`verified` 解密并检查清单，`isolated` 用 initdb 建独立目录，只监听本机 55433，核对数据库身份和实际路径后把隔离连接交给 Alembic。迁移沿这条连接执行，避免误连日常库。

`archive.import_archive` 在事务里按依赖顺序导入，保留外键约束，暂时停用会自动生成重复审计记录的业务触发器，再启用并校正审计序列。提交前比较一次，提交后重新连接再比较一次。`release` 最后才做恢复后的状态调整，所以快照比对不会被旧凭证清理干扰。

演练走到这里就停库并清理。正式恢复会再次确认目标为空、临时实例已停止，然后把已验证的数据目录改名为 `.local/pgdata`。程序不会自动开放 API。本次实测覆盖了隔离演练，未在使用中的电脑上执行正式切换。
