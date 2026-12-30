# 76 · 自己验证审计记录是否可信

## 实验一，撤权后旧草稿能否生效？

1. 按 [74](74-audit-lab.md) 创建待确认草稿，暂时不要保存。
2. 管理员把计划员改成查看者，打开审计页面，筛选「成员权限」。展开 `member.update`，检查原角色、当前角色和目标账号编号。
3. 用户切回旧页面时，前端可能已经更新权限并禁用按钮。如果没有发出请求，服务器就没有对应的拒绝记录。
4. 若旧页面发起提交，后端会重新查权限。用「接口拒绝与失败」和「拒绝」筛选，查找状态码 403，展开草稿编号核对。此时不应出现针对这次提交的 `input.apply`。

这两种情况都能阻止修改。浏览器负责避免误操作，后端负责检验真正发过来的请求。

## 实验二，PDF 失败时如何判断 Excel 有没有重做？

使用下面的自动化测试模拟文件渲染故障，无需破坏本机字体或删除报告。

```powershell
Set-Location backend  # 从仓库根目录执行
uv run --locked --env-file ../.env pytest tests/test_report_jobs.py -k only_failed_format -v
```

打开 [test_report_jobs.py](../backend/tests/test_report_jobs.py)，找到 `test_only_failed_format`。测试分别让 PDF 和 Excel 出错。以 PDF 出错为例，按同一报告编号查。

- `report.xlsx.succeeded` 说明 Excel 已经生成。
- `report.pdf.retry` 表示本次尝试失败，等待自动重试。此时还不能判断整个报告最终失败。
- `report.pdf.failed` 表示该步骤已经失败。查看累计尝试次数，再对照任务状态。
- 用户单独重试 PDF 后，观察新出现的 `report.pdf.queued`、`running` 和最终结果。若 Excel 没有新增的运行记录且文件仍可下载，说明已完成的结果被保留。

这些测试使用临时空间和隔离事务，结束后清理测试数据。管理员页面不会长期保留测试记录。

## 实验三，自动检查隔离、重复确认和回滚

```powershell
Set-Location backend  # 从仓库根目录执行
uv run --locked --env-file ../.env pytest tests/test_audit.py tests/test_rbac.py -v
```

对照 [test_audit.py](../backend/tests/test_audit.py) 阅读。

| 测试 | 应当观察到什么 |
|---|---|
| test_draft_chain_and_privacy | 同一张草稿确认两次只有一条 applied，四行修改只有四条行事件。另一个空间查不到，降权后无法进入审计 |
| test_journal_atomic_and_append_only | 人为抛出异常后事务回滚。多传入的密码、令牌和问题字段被丢弃。直接修改或删除现有记录会被触发器拦下 |
| test_worker_trace | 一次排程的三个版本能按任务编号查出，Worker 和用户操作来源可区分 |

## 实验四，在专用数据库里只读核对

本机连接 `127.0.0.1:55432`，库名和用户都是 `forgepilot`。先核对目标，再将示例中的空间编号替换成成员页显示的值。

```sql
SELECT current_database(), current_user, inet_server_port();
SELECT version_num FROM alembic_version;

SELECT id, occurred_at, origin, action, outcome, resource, trace_id, details
FROM audit_event
WHERE workspace_id = '替换为自己的空间编号'
ORDER BY id DESC
LIMIT 20;
```

想查完整处理顺序，再加 `AND trace_id = '复制的追踪编号'`，将排序改为 `ORDER BY id ASC`。直接使用数据库连接不会自动套用网页上的用户权限，务必带空间条件。

## 这套审计的边界

- [查询接口](../backend/app/audit.py) 只允许本空间管理员查看，使用固定字段、参数化查询和分页。前端只提供查询，不能改写或删除。
- 日志中仍有成员名、对象编号和操作时间，应按内部数据管理。日志详情按允许的字段选择，避免记录原始请求、密码、密钥、模型正文和文件内容。业务表仍按各自的用途保留原始内容。
- 普通 UPDATE 和 DELETE 受数据库触发器保护。删除整个工作空间时会级联清理审计数据。具有数据库管理权限的人仍可改变表和触发器，当前没有外部不可改写存档。
- 没有自动清理周期，保留时间由后续运维策略决定。当前记录关键操作和已识别的失败响应，不逐条记录普通页面查询，也不追溯升级前事件。
