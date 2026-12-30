# ForgePilot 完整业务场景源码实战讲解

[返回 ForgePilot 首页](../../README.md)

> 阅读说明　本文沿用同一笔一月排程业务。界面、编号、时间和数据库记录用于教学推演，部分代码和 SQL 省略了无关字段。排程和报告数值取自离线样例。源码链接按当前工作区标注，点击文件名可定位到相应行。场景 06 同时说明界面默认的 PDF 路径和后端双格式请求。

- [场景01：用户登录系统，并查询2027年1月份的生产数据](#scene1)
- [场景02：用户打开生产能力页面并定位 L1](#scene2)
- [场景03：用户生成2027年1月份的生产计划](#scene3)
- [场景04：将 L1 日产能提高到250件，然后重新试算](#scene4)
- [场景05：用户选择方案并确认正式生产计划](#scene5)
- [场景06：选择调整前的试算作基准，生成对比报告并导出 Excel、PDF](#scene6)
- [场景07：用户断网、Worker 重启、执行超时、重复点击](#scene7)
- [场景08：管理员排查为什么用户一直没有获得排程结果](#scene8)
- [最后：把八个场景完整串起来](#scene9)

我们把自己想象成某个工厂的生产计划员，从早上登录系统开始，完成一次完整的生产排程业务。

为了方便理解，下面八个场景尽量使用同一批业务数据、同一个用户、同一个会话、同一个排程任务。

## 一、先确定我们的模拟数据

> 源码定位　[inputs/samples.py · seed_inputs · 第 7 行](../../backend/app/inputs/samples.py#L7)　→　[rbac.py · 第 11 行](../../backend/app/rbac.py#L11)

### 1. 用户信息

| 属性 | 值 |
|---|---|
| 用户 | 张三 |
| 用户编号 | U001 |
| 工作空间 | W001 |
| 工厂名称 | 示范工厂 |
| 用户角色 | planner |
| 当前月份 | 2027年1月 |

### 2. 后续会用到的业务编号

| 编号 | 含义 |
|---|---|
| C001 | 张三创建的聊天会话 |
| M001 | 查询基础数据的消息 |
| M002 | 打开生产能力页面的消息 |
| M003 | 第一次生成生产计划的消息 |
| M004 | 修改产能并试算的消息 |
| M005 | 生成报告的消息 |
| T001 | 排程任务 |
| D001 | 修改草稿 |
| OP001 | 第一次排程操作 |
| OP002 | 第二次排程操作 |
| OP003 | 第三次排程操作 |
| P001 | 正式生产计划 |
| R001 | 排程报告 |

实际数据库中使用 UUID 等真实编号，下面为了便于阅读，使用简化编号。

### 3. 当前业务数据

假设工厂已经维护好了2027年1月份的生产数据。

#### 生产需求表 `production_demand`

| id | workspace_id | month | code | quantity | revision |
|---|---|---|---|---:|---:|
| D01 | W001 | 2027-01-01 | A | 300 | 1 |
| D02 | W001 | 2027-01-01 | B | 300 | 1 |
| D03 | W001 | 2027-01-01 | C | 200 | 1 |

#### 生产能力表 `production_capacity`

| id | workspace_id | month | code | daily_capacity | products | revision |
|---|---|---|---|---:|---|---:|
| L01 | W001 | 2027-01-01 | L1 | 200 | A、B | 1 |
| L02 | W001 | 2027-01-01 | L2 | 150 | B、C | 1 |

#### 工作日历表 `working_calendar`

| work_date | is_working |
|---|---|
| 2027-01-01 | false |
| 2027-01-02 | false |
| 2027-01-03 | false |
| 2027-01-04 | true |
| 2027-01-05 | true |
| 2027-01-06～31 | false |

#### 产品优先级表 `product_priority`

| code | priority |
|---|---|
| A | medium |
| B | high |
| C | low |

按照这组数据：

```text
总生产需求 = 300 + 300 + 200
          = 800件

每日生产能力 = 200 + 150
            = 350件

开工天数 = 2天

月度生产能力 = 350 × 2
            = 700件

理论缺口 = 800 - 700
         = 100件
```

我们整个业务的目标就是解决这100件的生产缺口。

下面正式开始。

---

<a id="scene1"></a>

# 场景01：用户登录系统，并查询2027年1月份的生产数据

这个场景你需要重点理解：

- 用户登录后，后端如何知道当前用户是谁？
- 用户发送消息以后，API 和 Worker 分别负责什么？
- AI 如何查询到真实的数据库数据？
- 工具调用记录存在哪里？
- SSE 如何将后台执行过程发送给用户？

---

## 一、用户第一次打开系统

> 源码定位　[auth.py · Credentials · 第 23 行](../../backend/app/auth.py#L23)　→　[auth.py · login · 第 88 行](../../backend/app/auth.py#L88)

用户打开 ForgePilot。

此时看到登录界面。

```text
┌─────────────────────────────────────┐
│                                     │
│             ForgePilot              │
│                                     │
│     用户名  [ 张三              ]   │
│                                     │
│     密码    [ ********          ]   │
│                                     │
│              [ 登录 ]               │
│                                     │
└─────────────────────────────────────┘
```

假设张三已经注册过了。

此时数据库 `chat_user` 中存在一条用户记录。

| id | username | workspace_id | roles | enabled |
|---|---|---|---|---|
| U001 | 张三 | W001 | {planner} | true |

当前还没有登录，因此假设 `chat_session` 表中没有张三的有效登录会话。

这里首先需要搞清楚两个概念。

| 表 | 作用 |
|---|---|
| `chat_user` | 记录系统中有哪些用户 |
| `chat_session` | 记录哪些登录凭据当前有效 |

用户退出登录以后，`chat_user` 依然存在。

退出登录时清理的是对应的登录会话。

---

## 二、用户点击登录按钮

用户点击【登录】。

浏览器向后端发送请求。

```http
POST /api/v1/auth/login
```

请求内容：

```json
{
    "username": "张三",
    "password": "******"
}
```

### 1. 请求首先进入 main.py

实际源码：[main.py · 第 36 行](../../backend/app/main.py#L36)

```python
@app.middleware("http")
async def protect(
    request: Request,
    call_next: RequestResponseEndpoint
):
```

这个中间件会对请求进行统一处理。

例如：

```python
request.state.trace = uuid4().hex
```

假设本次请求生成的追踪编号是：

```text
TRACE001
```

那么本次 HTTP 请求在执行过程中，就有一个唯一的追踪编号。

后面进行请求监控、异常排查时，可以使用这个编号关联相关记录。

随后请求继续向下执行。

```text
HTTP 请求
    ↓
main.py
    ↓
protect()
    ↓
auth.py
    ↓
login()
```

---

### 2. 进入 auth.py 查询用户

实际源码：[auth.py · 第 88 行](../../backend/app/auth.py#L88)

后端根据用户名查询数据库。

核心 SQL：

```sql
SELECT id, password_hash, enabled
FROM chat_user
WHERE username = :name
```

查询到：

| id | password_hash | enabled |
|---|---|---|
| U001 | 加密存储的口令摘要 | true |

程序接下来会判断：

```text
用户是否存在？
    ↓
用户是否启用？
    ↓
密码是否正确？
```

全部通过后，系统为用户创建登录凭据。

---

### 3. 新增 chat_session 记录

核心 SQL：

```sql
INSERT INTO chat_session(digest,user_id)
VALUES(:d,:uid)
```

假设生成的登录凭据为 `TOKEN001`。

数据库保存它对应的摘要。

此时 `chat_session`：

| digest | user_id | expires_at |
|---|---|---|
| TOKEN001对应的摘要 | U001 | 登录会话过期时间 |

同时，后端通过 Cookie 把登录凭据交给浏览器。

此后的请求携带这个 Cookie。

到这里，用户就登录成功了。

---

## 三、重点来了，后续请求为什么不需要再传 user_id？

> 源码定位　[rbac.py · principal · 第 56 行](../../backend/app/rbac.py#L56)

假设张三登录成功以后，准备查询生产能力。

浏览器不会在每一个请求里这样传：

```json
{
    "user_id": "U001",
    "workspace_id": "W001",
    "role": "planner"
}
```

因为这些数据如果由用户自行指定，后端就无法可靠地判断用户身份。

ForgePilot 当前通过 `identify()` 获取当前登录用户。

实际源码：[auth.py · 第 38 行](../../backend/app/auth.py#L38)

核心过程：

```text
浏览器携带 Cookie
        ↓
读取登录凭据
        ↓
计算凭据摘要
        ↓
查询 chat_session
        ↓
获得 user_id = U001
        ↓
查询对应用户及权限
        ↓
获得 workspace_id = W001
```

所以在后面的业务代码中，你经常会看到：

```python
user = identify(conn, request)
```

这行代码执行以后，后端就知道当前操作对应哪个用户。

---

## 四、后端如何知道张三有哪些权限？

> 源码定位　[rbac.py · required · 第 23 行](../../backend/app/rbac.py#L23)　→　[rbac.py · require · 第 73 行](../../backend/app/rbac.py#L73)

实际源码：[rbac.py · 第 11 行](../../backend/app/rbac.py#L11)

你的项目中定义了三种角色。

```python
READ = {
    "chat.use",
    "inputs.read",
    "tasks.read",
    "reports.read"
}
```

```python
ROLES = {
    "admin": {
        "members.manage",
        "audit.read",
        "monitor.read"
    },

    "viewer": READ,

    "planner": READ | {
        "inputs.write",
        "inputs.confirm",
        "tasks.write",
        "tasks.confirm",
        "reports.generate"
    }
}
```

张三的角色是：

```text
planner
```

所以他拥有：

| 权限 | 能做什么 |
|---|---|
| chat.use | 使用聊天助手 |
| inputs.read | 查询生产数据 |
| inputs.write | 修改生产数据 |
| inputs.confirm | 确认数据变更 |
| tasks.read | 查看排程任务 |
| tasks.write | 创建排程任务 |
| tasks.confirm | 确认正式计划 |
| reports.read | 查看报告 |
| reports.generate | 生成报告 |

这里你可能会有一个疑问。

**管理员 admin 是不是拥有所有权限？**

按照你当前项目中的实现，单独的 admin 只有管理相关权限。

如果某个人既需要管理员权限，又需要生产计划员权限，可以拥有两个角色。

```json
["admin", "planner"]
```

最终权限取两个角色的并集。

---

## 五、用户进入系统，打开生产需求页面

> 源码定位　[inputs/drafts.py · historical · 第 224 行](../../backend/app/inputs/drafts.py#L224)

此时用户看到的界面大概是：

```text
┌──────────────┬────────────────────────────────────────┐
│ 基础数据     │  生产需求                              │
│              │                                        │
│  生产需求    │  计划月份：2027-01   月度版本：v1     │
│  生产能力    │                                        │
│  工作日历    │  月需求：800    日产能：350           │
│  产品优先级  │  开工天数：2     月产能：700           │
│              │                                        │
│ 排程管理     │  产品编号    需求数量    优先级        │
│              │  A           300         中            │
│ 报告中心     │  B           300         高            │
│              │  C           200         低            │
└──────────────┴────────────────────────────────────────┘
```

页面加载过程中，后端主要收到两个请求。

### 第一个请求：查询当前月份有哪些输入版本

```http
GET /api/v1/input-versions/2027-01
```

进入：

[inputs/drafts.py · 第 209 行](../../backend/app/inputs/drafts.py#L209)

```python
def versions(...)
```

### 第二个请求：查询指定版本的生产数据

```http
GET /api/v1/input-versions/2027-01/1
```

进入：

```text
inputs/drafts.py
    └── historical()
            ↓
inputs/versions.py
    └── read_version()
```

---

## 六、这里有一个容易忽略的问题，数据库中一定已经有 v1 吗？

> 源码定位　[inputs/versions.py · read_version · 第 30 行](../../backend/app/inputs/versions.py#L30)　→　[inputs/service.py · snapshot · 第 46 行](../../backend/app/inputs/service.py#L46)

假设张三第一次使用这批数据，还没有进行过任何修改。

此时数据库的四张生产数据表都有数据。

但是 `input_version` 表可能是空的。

| workspace_id | month | version | snapshot |
|---|---|---|---|
| 暂无记录 | | | |

那么界面为什么能够显示 v1？

实际源码：[inputs/versions.py · 第 20 行](../../backend/app/inputs/versions.py#L20)

```python
def current(conn, params):
    return int(
        conn.execute(
            text("""
                SELECT coalesce(max(version),1)
                FROM input_version
                WHERE workspace_id=:workspace_id
                  AND month=:month
            """),
            params,
        ).scalar_one()
    )
```

注意：

```sql
coalesce(max(version), 1)
```

当数据库中还没有版本记录时，直接返回1。

接下来读取 v1 数据时：

```python
if result is None and version == 1 and current(conn, params) == 1:
    return snapshot(conn, params)
```

也就是说：

```text
查询 input_version
        ↓
没有找到 v1
        ↓
判断当前是不是初始版本
        ↓
是
        ↓
直接读取四张生产业务表
        ↓
组装成一份完整的输入快照返回
```

**第一次真正修改生产数据时，系统才会将原始 v1 保存到版本表中。**

这个机制在后面修改 L1 日产能时非常重要。

---

## 七、用户打开 AI 助手并发送第一条消息

> 源码定位　[chat.py · Question · 第 36 行](../../backend/app/chat.py#L36)　→　[chat.py · submit · 第 134 行](../../backend/app/chat.py#L134)

张三点击 AI 助手。

输入：

> 查询2027年1月的四类基础数据。

此时界面：

```text
┌───────────────────────────────────────┐
│ AI 助手                               │
│                                       │
│ 用户                                  │
│ 查询2027年1月的四类基础数据。         │
│                                       │
│ ForgePilot                            │
│ 正在处理……                            │
│                                       │
└───────────────────────────────────────┘
```

那么用户发送这句话以后，程序到底做了什么？

---

## 八、首先创建 conversation

> 源码定位　[chat.py · conversation · 第 91 行](../../backend/app/chat.py#L91)

假设张三之前没有创建过聊天会话。

浏览器首先请求：

```http
POST /api/v1/conversations
```

进入：

[chat.py · 第 87 行](../../backend/app/chat.py#L87)

```python
def create(...)
```

数据库 `conversation` 新增一条记录。

| id | owner_id | title |
|---|---|---|
| C001 | U001 | 查询2027年1月的四类基础数据 |

到这里，只创建了一个聊天窗口。

还没有真正保存用户的聊天消息。

你可以把它理解为：

```text
conversation
    │
    └── 聊天窗口 C001
            │
            └── 当前还没有消息
```

---

## 九、真正提交用户消息，新增 chat_turn

> 源码定位　[chat.py · chat_turn · 第 201 行](../../backend/app/chat.py#L201)

接下来浏览器发送：

```http
POST /api/v1/conversations/C001/turns
```

请求体示例：

```json
{
    "question": "查询2027年1月的四类基础数据",
    "provider": "demo",
    "page_context": {
        "kind": "demand",
        "month": "2027-01",
        "version": 1,
        "row_id": null,
        "form": "closed",
        "dirty": false
    }
}
```

同时携带：

```http
Idempotency-Key: KEY001
```

这里用 KEY001 代替实际 UUID。

实际源码：[chat.py · 第 134 行](../../backend/app/chat.py#L134)

```python
def submit(
    request: Request,
    cid: UUID,
    data: Question,
    idempotency_key: Annotated[UUID, Header()]
)
```

这个接口主要做以下事情。

```text
1. 判断用户是否已登录
2. 判断当前会话是否属于张三
3. 判断是否重复提交
4. 判断当前会话是否已有正在生成的消息
5. 检查模型配置
6. 解析当前页面上下文
7. 查找当前关联的排程任务
8. 新增 chat_turn
9. 写入第一条 turn_event
```

此时数据库新增一条 `chat_turn`：

| 字段 | 值 |
|---|---|
| id | M001 |
| conversation_id | C001 |
| request_key | KEY001 |
| question | 查询2027年1月的四类基础数据 |
| answer | 空字符串 |
| provider | demo |
| status | queued |
| schedule_ref | NULL |
| schedule | NULL |
| report | NULL |
| seq | 1 |

注意此时：

```text
status = queued
```

说明这条消息已经保存到数据库，等待 Worker 处理。

**到这里，AI 还没有开始回答，生产数据也还没有被查询。**

---

## 十、为什么还要新增一条 turn_event？

在新增完 `chat_turn` 以后，代码还会执行：

```python
emit(
    conn,
    tid,
    "status",
    {"status": "queued"}
)
```

实际源码：[events.py · 第 11 行](../../backend/app/events.py#L11)

核心 SQL：

```sql
WITH updated AS (
    UPDATE chat_turn
    SET seq = seq + 1,
        updated_at = now()
    WHERE id = :t
    RETURNING seq
)
INSERT INTO turn_event(
    turn_id,
    seq,
    kind,
    payload
)
SELECT
    :t,
    seq,
    :k,
    CAST(:p AS jsonb)
FROM updated
```

执行以后：

`turn_event` 表：

| turn_id | seq | kind | payload |
|---|---:|---|---|
| M001 | 1 | status | {"status":"queued"} |

同时：

`chat_turn.seq = 1`

这两张表的区别是什么？

| 表 | 作用 |
|---|---|
| chat_turn | 保存当前这次问答的最新状态和完整回答 |
| turn_event | 保存这次问答执行过程中产生的事件 |

例如一本书：

```text
chat_turn
    └── 当前完整的文章内容

turn_event
    ├── 第一次写入了什么
    ├── 第二次写入了什么
    ├── 第三次调用了哪个工具
    └── 最终什么时候完成
```

后面用户断网重新连接时，就需要用到 `turn_event`。

---

## 十一、此时 API 已经执行结束了

> 源码定位　[chat.py · 第 215 行](../../backend/app/chat.py#L215)

`chat.py` 的 `submit()` 最终返回：

```python
return {"id": tid}
```

HTTP 响应：

```http
202 Accepted
```

```json
{
    "id": "M001"
}
```

这里你需要特别注意。

**API 接收到用户消息以后，并没有在当前 HTTP 请求中一直等待 AI 回答完成。**

当前 API 已完成的工作是：

```text
接收问题
    ↓
保存数据库
    ↓
标记消息等待处理
    ↓
返回消息编号 M001
```

那么问题来了。

谁去真正处理 M001？

---

## 十二、Worker 是怎么知道数据库中有一条新消息的？

实际源码：[worker.py · 第 42 行](../../backend/app/worker.py#L42)

你的 Worker 进程启动后，一直在执行以下逻辑。

```python
while True:
    try:
        if not run_one():
            time.sleep(0.5)
```

这里的：

```python
run_one()
```

来自：

[generation.py · 第 55 行](../../backend/app/generation.py#L55)

```python
def run_one() -> bool:
    job = claim()

    if not job:
        return False
```

继续进入 `claim()`。

实际源码：[generation.py · 第 20 行](../../backend/app/generation.py#L20)

核心 SQL：

```sql
SELECT *
FROM chat_turn
WHERE status='queued'
ORDER BY created_at
FOR UPDATE SKIP LOCKED
LIMIT 1
```

此时数据库：

| id | question | status |
|---|---|---|
| M001 | 查询2027年1月的四类基础数据 | queued |

Worker 正好查询到了 M001。

于是将它领取走。

接下来执行：

```sql
UPDATE chat_turn
SET status='streaming'
WHERE id='M001'
```

数据库变化：

| id | 修改前 | 修改后 |
|---|---|---|
| M001 | queued | streaming |

同时新增一条事件：

| turn_id | seq | kind | payload |
|---|---:|---|---|
| M001 | 1 | status | {"status":"queued"} |
| M001 | 2 | status | {"status":"streaming"} |

完整关系：

```text
API 进程                         Worker 进程
    │                                │
    │ INSERT chat_turn               │
    │ status=queued                  │
    │                                │
    └──────────► PostgreSQL ◄────────┘
                      │              定时查询 queued
                      │
                      ▼
               领取 M001
                      │
                      ▼
              status=streaming
```

这里 API 和 Worker 之间通过 PostgreSQL 中的任务记录进行协作。

当前项目没有要求 API 直接调用 Worker 的某个 HTTP 接口来通知它。

---

## 十三、如果启动了两个 Worker，会不会同时处理 M001？

> 源码定位　[generation.py · 第 31 行](../../backend/app/generation.py#L31)　→　[generation.py · 第 35 行](../../backend/app/generation.py#L35)

假设现在有两个 Worker。

```text
Worker A
Worker B
```

它们几乎同时执行：

```sql
SELECT *
FROM chat_turn
WHERE status='queued'
FOR UPDATE SKIP LOCKED
LIMIT 1
```

假设 Worker A 先拿到了 M001 的行锁。

此时：

```text
Worker A
    └── 锁定 M001

Worker B
    └── 发现 M001 已经被锁定
            ↓
        SKIP LOCKED
            ↓
        跳过 M001
```

Worker A 接着将 M001 修改为 streaming 并提交事务。

之后 Worker B 再查询时，M001 已经不符合：

```sql
WHERE status='queued'
```

因此不会再次领取这条消息。

这里：

```sql
FOR UPDATE SKIP LOCKED
```

解决了多个 Worker 并发领取同一条待处理记录的问题。

后面的排程作业、报告作业中，也会看到类似设计。

---

## 十四、Worker 获取用户问题后，是否直接调用大模型？

> 源码定位　[generation.py · 第 39 行](../../backend/app/generation.py#L39)　→　[rbac.py · turn_permissions · 第 78 行](../../backend/app/rbac.py#L78)

继续看：

[generation.py · 第 55 行](../../backend/app/generation.py#L55)

```python
for delta in stream(
    provider,
    model,
    messages,
    usage,
    tid,
    context
):
```

进入：

[providers.py · 第 43 行](../../backend/app/providers.py#L43)

```python
def stream(
    provider,
    model,
    messages,
    usage,
    tid,
    context=None
):
```

此时程序中维护的数据大概是：

```python
provider = "demo"

tid = "M001"

messages = [
    {
        "role": "user",
        "content": "查询2027年1月的四类基础数据"
    }
]
```

如果当前会话中已经有历史问答，`claim()` 还会查询最近完成的聊天记录。

你当前代码限制：

```text
最多10轮已完成的历史消息
同时受16000字符预算限制
```

接下来进入 `providers.stream()`。

首先再次检查当前用户权限。

```python
with engine.connect() as conn:
    grants = turn_permissions(conn, tid)
```

为什么 API 已经检查过权限，Worker 还要检查？

假设：

```text
09:00:00 张三提交消息
09:00:01 管理员撤销张三的聊天权限
09:00:02 Worker 才领取消息
```

如果 Worker 完全依赖用户发送消息时的权限，已经被撤销权限的操作仍可能继续执行。

所以 Worker 会根据当前数据库记录重新判断权限。

---

## 十五、规则路由如何识别这是查询生产数据？

> 源码定位　[command_router.py · 第 284 行](../../backend/app/command_router.py#L284)　→　[tools/demo.py · answer · 第 142 行](../../backend/app/tools/demo.py#L142)

在 `providers.py` 中：

```python
schedule = (
    assistant.intent(question)
    or assistant.linked_change(tid, question)
)
```

首先判断是否属于排程相关意图。

当前问题是：

> 查询2027年1月的四类基础数据。

这里不会被当成生成生产计划。

接下来：

```python
local = command_router.route(
    question,
    context,
    tid,
    grants,
    usage,
    schedule=schedule
)
```

进入：

[command_router.py · 第 246 行](../../backend/app/command_router.py#L246)

你当前项目中有专门的四类数据查询规则。

核心代码：

```python
if re.fullmatch(
    rf"(?:{READ})(?:{MONTH}的?)?(?:四类|全部|所有)基础数据",
    q
):
    rule = "query_all"

    if "inputs.read" not in grants:
        return "当前角色无权查询基础数据。"

    month = month_for(q, ctx)

    return demo.answer(
        tid,
        [{"content": month + " 四类基础数据"}],
        ctx
    )
```

所以这句话的执行结果是：

```text
question = 查询2027年1月的四类基础数据

匹配规则 = query_all

提取月份 = 2027-01

权限判断 = inputs.read

进入工具查询流程
```

**当前这条明确的查询即使选择了在线模型，也可以在本地规则中直接处理。**

它不需要先让大模型理解一次，再决定查询哪张业务表。

---

## 十六、程序如何知道需要调用哪四个工具？

进入：

[tools/demo.py · 第 98 行](../../backend/app/tools/demo.py#L98)

当前查询会组织出对应的工具调用。

工具注册信息在：

[tools/registry.py · 第 69 行](../../backend/app/tools/registry.py#L69)

| 工具名称 | 对应业务 | 对应数据库表 |
|---|---|---|
| query_production_demand | 查询生产需求 | production_demand |
| query_production_capacity | 查询生产能力 | production_capacity |
| query_working_calendar | 查询工作日历 | working_calendar |
| query_product_priority | 查询优先级 | product_priority |

程序组织出的调用可以理解为：

```python
calls = [
    (
        "query_production_demand",
        {"month": "2027-01"}
    ),
    (
        "query_production_capacity",
        {"month": "2027-01"}
    ),
    (
        "query_working_calendar",
        {"month": "2027-01"}
    ),
    (
        "query_product_priority",
        {"month": "2027-01"}
    )
]
```

接下来进入统一工具执行器：

[tools/executor.py · 第 94 行](../../backend/app/tools/executor.py#L94)

```python
def execute(tid, calls):
```

首先：

```python
parsed = parse_calls(calls)
```

检查工具名称、参数格式和调用范围。

然后为每一个工具生成唯一调用编号。

```python
ids = [
    str(uuid4())
    for _ in parsed
]
```

假设生成：

| 工具 | 调用编号 |
|---|---|
| 查询生产需求 | CALL001 |
| 查询生产能力 | CALL002 |
| 查询工作日历 | CALL003 |
| 查询优先级 | CALL004 |

---

## 十七、为什么用户可以看到 AI 正在调用哪些工具？

> 源码定位　[events.py · emit · 第 11 行](../../backend/app/events.py#L11)

因为工具真正执行之前，程序首先执行了：

```python
trace(
    tid,
    "tool.start",
    [...]
)
```

实际源码：[tools/executor.py · 第 81 行](../../backend/app/tools/executor.py#L81)

`trace()` 内部又调用：

```python
emit(conn, tid, kind, event)
```

于是 `turn_event` 表继续新增记录。

| turn_id | seq | kind | 主要内容 |
|---|---:|---|---|
| M001 | 1 | status | queued |
| M001 | 2 | status | streaming |
| M001 | 3 | tool.start | CALL001 查询需求 |
| M001 | 4 | tool.start | CALL002 查询产能 |
| M001 | 5 | tool.start | CALL003 查询日历 |
| M001 | 6 | tool.start | CALL004 查询优先级 |

其中一条 `payload` 内容示例：

```json
{
    "id": "CALL002",
    "name": "query_production_capacity",
    "args": {
        "month": "2027-01"
    }
}
```

此时用户界面就可以展示：

```text
ForgePilot 正在查询生产数据

  ◉ 查询生产需求
  ◉ 查询生产能力
  ◉ 查询工作日历
  ◉ 查询产品优先级
```

这里需要注意，工具调用的过程也被持久化了。

所以以后用户打开历史聊天会话时，仍然可以看到之前的工具调用过程。

---

## 十八、工具真正执行，查询数据库

> 源码定位　[inputs/service.py · read_rows · 第 35 行](../../backend/app/inputs/service.py#L35)

进入：

[tools/executor.py · 第 166 行](../../backend/app/tools/executor.py#L166)

```python
def run_batch(tid, parsed):
```

工具执行过程中，程序需要确定：

```text
当前操作用户是谁？
    ↓
U001

属于哪个工作空间？
    ↓
W001

查询哪个月份？
    ↓
2027-01

是否有查询权限？
    ↓
inputs.read
```

生产能力查询对应的 SQL 可以简化理解为：

```sql
SELECT *
FROM production_capacity
WHERE workspace_id='W001'
  AND month='2027-01-01'
```

查询结果：

| code | daily_capacity | products |
|---|---:|---|
| L1 | 200 | A、B |
| L2 | 150 | B、C |

其他三类数据同样读取对应的业务记录。

随后工具执行器汇总查询结果，并记录 `tool.result` 事件。

此时 `turn_event`：

| seq | kind | 内容 |
|---:|---|---|
| 1 | status | queued |
| 2 | status | streaming |
| 3 | tool.start | 查询需求 |
| 4 | tool.start | 查询产能 |
| 5 | tool.start | 查询日历 |
| 6 | tool.start | 查询优先级 |
| 7 | tool.result | 需求查询完成 |
| 8 | tool.result | 产能查询完成 |
| 9 | tool.result | 日历查询完成 |
| 10 | tool.result | 优先级查询完成 |

这里的序号按本次示例展示，实际数量会随调用和输出过程变化。

---

## 十九、Worker 如何把查询结果变成聊天回答？

> 源码定位　[generation.py · 第 71 行](../../backend/app/generation.py#L71)　→　[events.py · emit · 第 11 行](../../backend/app/events.py#L11)

工具查询完成以后，回答内容回到：

```text
tools/demo.py
    ↓
command_router.py
    ↓
providers.py
    ↓
generation.py
```

在 `generation.py` 中：

```python
for delta in stream(...):
```

每获得一个文本片段，就执行类似以下 SQL：

```sql
UPDATE chat_turn
SET answer = answer || :delta
WHERE id = :t
  AND status = 'streaming'
```

假设第一段回答是：

```text
2027年1月生产数据如下。
```

此时：

| id | answer | status |
|---|---|---|
| M001 | 2027年1月生产数据如下。 | streaming |

接下来又获得一段：

```text
生产需求合计800件。
```

数据库：

| id | answer | status |
|---|---|---|
| M001 | 2027年1月生产数据如下。生产需求合计800件。 | streaming |

与此同时，每次追加回答都会调用：

```python
emit(
    conn,
    tid,
    "delta",
    {"text": delta}
)
```

因此 `turn_event` 会继续新增文本事件。

---

## 二十、用户界面的文字为什么可以实时出现？

> 源码定位　[chat.py · events · 第 289 行](../../backend/app/chat.py#L289)　→　[api.ts · 第 172 行](../../web/src/api.ts#L172)

这就涉及 SSE。

用户发送问题、获得 M001 后，浏览器会读取会话记录，并在发现消息仍然活跃时建立 SSE 连接。

```http
GET /api/v1/turns/M001/events?after=0
```

实际源码：[chat.py · 第 267 行](../../backend/app/chat.py#L267)

```python
async def events(...)
```

后端持续读取：

```text
turn_event
```

例如：

```sql
SELECT *
FROM turn_event
WHERE turn_id='M001'
  AND seq > 0
ORDER BY seq
```

然后将事件通过 SSE 发送给浏览器。

```text
id: 1
event: status
data: {"status":"queued"}

id: 2
event: status
data: {"status":"streaming"}

id: 3
event: tool.start
data: {"name":"query_production_demand"}

...

id: 11
event: delta
data: {"text":"2027年1月生产数据如下。"}
```

这里你需要把三个程序之间的关系搞清楚。

```text
                    PostgreSQL
                  ┌──────────────┐
                  │ chat_turn    │
                  │ turn_event   │
                  └──────────────┘
                    ▲          │
                    │          │
              写入事件         │ 查询事件
                    │          ▼
                Worker       FastAPI
                               │
                               │ SSE
                               ▼
                            用户浏览器
```

**Worker 负责生成内容并写入事件，FastAPI 负责读取事件并通过 SSE 返回给浏览器。**

---

## 二十一、整个问答什么时候结束？

> 源码定位　[generation.py · 第 98 行](../../backend/app/generation.py#L98)

当回答生成完成以后，`generation.py` 执行：

```sql
UPDATE chat_turn
SET status='completed'
WHERE id='M001'
  AND status='streaming'
```

随后写入最终事件：

```python
emit(
    conn,
    tid,
    "turn.done",
    {...}
)
```

最终 `chat_turn` 表：

| id | conversation_id | question | status | answer |
|---|---|---|---|---|
| M001 | C001 | 查询2027年1月的四类基础数据 | completed | 完整查询结果 |

用户界面：

```text
用户：

查询2027年1月的四类基础数据。

ForgePilot：

✓ 查询生产需求
✓ 查询生产能力
✓ 查询工作日历
✓ 查询产品优先级

2027年1月生产数据

生产需求
  产品A：300件
  产品B：300件
  产品C：200件

生产能力
  L1：200件/日
  L2：150件/日

工作日历
  开工天数：2天

月度理论产能：700件
总需求：800件
理论缺口：100件
```

这是根据查询结果整理的界面示意，实际回答措辞由对应处理逻辑决定。

---

## 二十二、场景01执行完，整个数据库发生了什么变化？

> 源码定位　[chat.py · history · 第 115 行](../../backend/app/chat.py#L115)　→　[monitoring.py · observe · 第 41 行](../../backend/app/monitoring.py#L41)　→　[audit.py · record · 第 44 行](../../backend/app/audit.py#L44)

| 数据库表 | 变化 |
|---|---|
| chat_user | 原用户仍然存在 |
| chat_session | 新增登录会话 |
| conversation | 新增 C001 |
| chat_turn | 新增 M001，最终 completed |
| turn_event | 新增状态、工具、文本、结束事件 |
| production_demand | 未修改 |
| production_capacity | 未修改 |
| working_calendar | 未修改 |
| product_priority | 未修改 |
| input_version | 未发生业务版本变更 |
| planning_task | 尚未创建 |
| planning_job | 尚未创建 |
| production_plan | 尚未创建 |
| audit_event | 按实际操作记录审计事件 |
| runtime_request | 按监控条件记录请求 |

到这里，用户完成了登录以及首次业务数据查询。

---

<a id="scene2"></a>

# 场景02：用户打开生产能力页面并定位 L1

现在张三发现：

```text
生产需求800件
生产能力700件
缺口100件
```

他准备查看 L1 的具体情况。

于是继续在刚才的聊天会话中发送：

> 打开2027年1月生产能力页面，定位L1。

这个场景的核心问题是：

**后端程序运行在服务器上，它怎么能够让用户电脑上的浏览器自动跳转页面？**

---

## 一、新增第二条 chat_turn

> 源码定位　[chat.py · submit · 第 134 行](../../backend/app/chat.py#L134)　→　[chat.py · chat_turn · 第 201 行](../../backend/app/chat.py#L201)

当前会话仍然是：

```text
C001
```

再次调用：

```http
POST /api/v1/conversations/C001/turns
```

新增 M002。

| id | conversation_id | question | status |
|---|---|---|---|
| M001 | C001 | 查询2027年1月的四类基础数据 | completed |
| M002 | C001 | 打开生产能力页面并定位L1 | queued |

原来的 M001 没有被覆盖。

---

## 二、当前用户在哪个页面，后端是怎么知道的？

> 源码定位　[pages.py · resolve · 第 69 行](../../backend/app/pages.py#L69)　→　[chat.py · 第 177 行](../../backend/app/chat.py#L177)

假设张三发送消息时仍在生产需求页面，并且已经选中了产品 A。

本次请求会带上：

```json
{
    "question": "打开2027年1月生产能力页面，定位L1",
    "provider": "demo",
    "page_context": {
        "kind": "demand",
        "month": "2027-01",
        "version": 1,
        "row_id": "D01",
        "form": "closed",
        "dirty": false
    }
}
```

其中：

| 字段 | 含义 |
|---|---|
| kind | 当前位于生产需求页面 |
| month | 当前展示2027年1月 |
| version | 当前展示的是输入版本v1 |
| row_id | 当前选中了产品A |
| form | 当前没有打开编辑表单 |
| dirty | 当前没有未保存的表单修改 |

实际源码：[pages.py · 第 59 行](../../backend/app/pages.py#L59)

在 `chat.submit()` 中：

```python
context = (
    resolve(
        conn,
        identify(conn, request),
        data.page_context
    )
    if data.page_context
    else None
)
```

程序会根据用户、月份、版本以及选中的记录编号，读取数据库中对应的数据并核实页面信息。

最后将解析后的上下文保存在：

```text
chat_turn.page_context
```

所以以后即使张三已经跳到了生产能力页面，M002 当时提交的上下文仍然能够说明：

```text
发送这句话时，用户位于生产需求页面。
```

---

## 三、Worker 领取 M002，开始判断用户想做什么

> 源码定位　[providers.py · stream · 第 43 行](../../backend/app/providers.py#L43)　→　[command_router.py · route · 第 246 行](../../backend/app/command_router.py#L246)

前面的过程和场景01一样。

```text
M002 queued
    ↓
generation.claim()
    ↓
M002 streaming
    ↓
providers.stream()
    ↓
command_router.route()
```

这一次规则路由识别出来的是页面操作。

程序需要从用户指令中提取三个关键条件。

```text
目标页面 = 生产能力

目标月份 = 2027-01

目标记录 = L1
```

对应的业务参数可以理解为：

```json
{
    "kind": "capacity",
    "month": "2027-01",
    "target": "L1"
}
```

接下来进入：

[navigation.py · 第 201 行](../../backend/app/navigation.py#L201)

```python
def dispatch(...):
```

---

## 四、后端生成一条页面操作指令

> 源码定位　[navigation.py · dispatch · 第 201 行](../../backend/app/navigation.py#L201)　→　[navigation.py · 第 241 行](../../backend/app/navigation.py#L241)

假设系统为本次页面操作生成：

```text
action_id = ACT001
```

此时会构造页面操作信息。

简化结构：

```json
{
    "id": "ACT001",
    "args": {
        "kind": "capacity",
        "month": "2027-01",
        "target": "L1"
    }
}
```

接下来执行：

```python
emit(
    conn,
    tid,
    "tool.start",
    {...}
)

emit(
    conn,
    tid,
    "page.action",
    action
)
```

数据库 `turn_event`：

| turn_id | seq | kind | 内容 |
|---|---:|---|---|
| M002 | 1 | status | queued |
| M002 | 2 | status | streaming |
| M002 | 3 | tool.start | 开始页面操作 |
| M002 | 4 | page.action | 打开生产能力页面并定位L1 |

此时：

`chat_turn`：

| id | status | answer |
|---|---|---|
| M002 | streaming | 尚未生成最终回答 |

这里有一个关键问题。

**后端已经把页面操作指令发出去了，它现在能直接告诉用户“已经成功打开L1”吗？**

不能。

因为此时后端还不知道浏览器是否真的完成了页面跳转。

---

## 五、为什么代码中要抛出 AwaitPage？

在 `navigation.py` 中，页面动作发出以后，会通过 `AwaitPage` 中止当前这条生成路径。

回到：

[generation.py · 第 81 行](../../backend/app/generation.py#L81)

```python
except AwaitPage:
    return True
```

你可能第一次看到这里会觉得奇怪。

为什么正常业务操作还要抛异常？

这个 `AwaitPage` 在当前流程中承担的是控制流程的作用。

它告诉 `run_one()`：

```text
当前问题需要等待浏览器执行页面操作。

现在先结束这次 Worker 调用。

不要把 chat_turn 修改成 completed。

后续由页面回执接口完成这次聊天。
```

因此：

```text
Worker 已经执行完当前函数
```

但：

```text
chat_turn.status 仍然是 streaming
```

此时 Worker 已经能够去领取其他用户的消息。

它不需要一直占用当前执行循环等待张三的浏览器返回结果。

---

## 六、浏览器通过 SSE 收到 page.action

> 源码定位　[chat.py · events · 第 289 行](../../backend/app/chat.py#L289)　→　[navigation.py · 第 242 行](../../backend/app/navigation.py#L242)　→　[App.vue · 第 391 行](../../web/src/App.vue#L391)　→　[Inputs.vue · 第 253 行](../../web/src/Inputs.vue#L253)

浏览器原本已经订阅：

```http
GET /api/v1/turns/M002/events
```

现在收到：

```text
id: 4
event: page.action
data: {
    "id": "ACT001",
    "args": {
        "kind": "capacity",
        "month": "2027-01",
        "target": "L1"
    }
}
```

浏览器收到这条指令后，执行真实的页面操作。

```text
检查当前页面是否允许切换
        ↓
检查是否存在未保存的编辑内容
        ↓
打开生产能力页面
        ↓
加载2027年1月的数据
        ↓
查找编号等于L1的记录
        ↓
定位并高亮该记录
```

此时界面从：

```text
生产需求

产品A   300
产品B   300
产品C   200
```

变为：

```text
生产能力

计划月份：2027-01       版本：v1

┌────────────────────────────────────┐
│ 产线编号    日产能    支持产品     │
├────────────────────────────────────┤
│ ▶ L1        200       A、B         │
│   L2        150       B、C         │
└────────────────────────────────────┘

已选 L1
```

注意：

```text
L1 已经被选中
```

但数据库：

```text
production_capacity.daily_capacity = 200
```

没有发生任何修改。

---

## 七、浏览器执行成功以后，为什么还需要发送一次请求？

> 源码定位　[chat.py · page_result · 第 219 行](../../backend/app/chat.py#L219)

因为浏览器已经完成页面跳转，但后端仍然在等结果。

此时浏览器请求：

```http
POST /api/v1/turns/M002/page-actions/ACT001/result
```

请求体示例：

```json
{
    "outcome": "ok",
    "count": 1
}
```

同时携带最初提交 M002 时使用的请求键。

进入：

```text
chat.py
    └── page_result()
            ↓
navigation.py
    └── receive()
```

实际源码：[navigation.py · 第 320 行](../../backend/app/navigation.py#L320)

```python
if not row or row.payload["id"] != str(action_id):
    raise HTTPException(
        409,
        "操作已结束或请求不匹配"
    )
```

后端需要核实：

```text
M002 是否仍然在等待页面结果？

ACT001 是否就是之前发送的操作？

请求键是否对应最初的消息？

本次操作是否已经超时？

是否真的找到了目标记录？
```

检查通过后，进入 `complete()`。

---

## 八、页面回执处理完成，聊天才真正结束

> 源码定位　[navigation.py · complete · 第 262 行](../../backend/app/navigation.py#L262)　→　[navigation.py · 第 294 行](../../backend/app/navigation.py#L294)

后端继续写入事件：

```text
tool.result
delta
turn.done
```

最终 `turn_event`：

| turn_id | seq | kind | 内容 |
|---|---:|---|---|
| M002 | 1 | status | queued |
| M002 | 2 | status | streaming |
| M002 | 3 | tool.start | 开始执行页面操作 |
| M002 | 4 | page.action | ACT001 |
| M002 | 5 | tool.result | 页面操作成功 |
| M002 | 6 | delta | 已打开生产能力页面并定位L1 |
| M002 | 7 | turn.done | completed |

`chat_turn`：

| id | status | answer |
|---|---|---|
| M002 | completed | 已打开生产能力页面并定位L1 |

完整流程：

```text
张三发送消息
      │
      ▼
chat_turn M002
      │
      ▼
Worker 识别页面操作
      │
      ▼
写入 page.action
      │
      ▼
Worker 结束本次处理
      │
      │  此时 M002 仍然 streaming
      ▼
SSE 将指令发给浏览器
      │
      ▼
浏览器打开页面并定位L1
      │
      ▼
浏览器发送执行回执
      │
      ▼
navigation.receive()
      │
      ▼
chat_turn M002 = completed
```

---

## 九、如果浏览器没有返回执行结果怎么办？

假设后端已经写入：

```text
page.action ACT001
```

结果张三突然关掉浏览器。

此时数据库：

```text
M002.status = streaming
```

也没有收到：

```text
tool.result
```

这条消息会不会永远卡住？

你的项目中，Worker 还有一个定时心跳逻辑。

实际源码：[worker.py · 第 19 行](../../backend/app/worker.py#L19)

```python
def heartbeat():
    with engine.begin() as conn:
        verify_target(conn)

        expire_actions(conn)
```

进入：

[navigation.py · 第 331 行](../../backend/app/navigation.py#L331)

`expire_actions()` 会扫描仍在等待回执且已经超过规定时间的动作。

当前代码中包含约30秒的等待超时判断。

一旦满足超时条件，系统按照超时结果完成该动作，让聊天轮次能够结束。

因此会出现以下几种情况：

| 情况 | 最终结果 |
|---|---|
| 浏览器成功定位L1 | 返回成功回执 |
| 浏览器找不到L1 | 返回执行失败结果 |
| 用户正在编辑表单 | 阻止页面切换 |
| 用户发送后主动切换页面 | 当前操作可能被判定为上下文已变化 |
| 浏览器关闭，没有回执 | 后台扫描并处理超时 |

---

<a id="scene3"></a>

# 场景03：用户生成2027年1月份的生产计划

现在张三已经知道当前一月份的产能不足。

他想先算一下，按照现有生产能力，具体哪个产品无法完成。

于是继续发送：

> 帮我生成2027年1月份的生产计划。

从这个场景开始，我们才正式进入生产排程核心业务。

---

## 一、新增第三条聊天消息 M003

> 源码定位　[chat.py · submit · 第 134 行](../../backend/app/chat.py#L134)　→　[providers.py · stream · 第 43 行](../../backend/app/providers.py#L43)　→　[planning/assistant.py · intent · 第 52 行](../../backend/app/planning/assistant.py#L52)

当前 `chat_turn` 表：

| id | conversation_id | question | status |
|---|---|---|---|
| M001 | C001 | 查询四类基础数据 | completed |
| M002 | C001 | 打开生产能力页面定位L1 | completed |
| M003 | C001 | 生成2027年1月份生产计划 | queued |

经过 Worker 领取后：

```text
M003.status = streaming
```

进入：

```text
generation.run_one()
    ↓
providers.stream()
    ↓
planning.assistant.intent()
```

这次识别出来的是排程意图。

---

## 二、系统如何确定用户需要新建一份排程？

> 源码定位　[planning/assistant.py · offline · 第 79 行](../../backend/app/planning/assistant.py#L79)

实际源码：

[planning/assistant.py · 第 36 行](../../backend/app/planning/assistant.py#L36)

当前排程助手支持多种操作。

```python
action: Literal[
    "start",
    "regenerate",
    "trial",
    "change",
    "fork",
    "select",
    "review",
    "sync",
    "inspect"
]
```

分别代表：

| action | 用户意图 |
|---|---|
| start | 创建新的排程任务 |
| regenerate | 使用当前绑定输入重新计算 |
| trial | 私有试算 |
| change | 修改约束后计算 |
| fork | 创建历史分支 |
| select | 选择候选方案 |
| review | 核对正式计划 |
| sync | 使用最新生效输入 |
| inspect | 查看排程结果 |

当前用户的问题是：

```text
生成2027年1月份生产计划
```

之前没有任何排程任务。

所以得到：

```json
{
    "action": "start"
}
```

进入：

[planning/assistant.py · 第 121 行](../../backend/app/planning/assistant.py#L121)

```python
def propose(tid, q, proposal):
```

后端检查用户权限、排程月份、当前生效输入版本。

构造排程建议。

---

## 三、此时 AI 已经回答用户了，但排程任务还没有创建

> 源码定位　[planning/assistant.py · 第 253 行](../../backend/app/planning/assistant.py#L253)　→　[generation.py · 第 98 行](../../backend/app/generation.py#L98)

`chat_turn` 表：

| id | question | status |
|---|---|---|
| M003 | 生成2027年1月生产计划 | completed |

M003 对应的 `schedule` 字段：

```json
{
    "action": "start",
    "month": "2027-01",
    "version": 1,
    "task_id": null,
    "revision": 0,
    "handled": false
}
```

用户界面：

```text
┌───────────────────────────────────────┐
│ 2027-01 · 排程助手                    │
│                                       │
│ 当前生效输入版本：v1                  │
│ 当前状态：尚未开始                    │
│                                       │
│ 请核对排程输入，确认后开始计算。      │
│                                       │
│       [ 创建并开始排程 ]              │
└───────────────────────────────────────┘
```

此时如果查询数据库：

| 表 | 新增记录数 |
|---|---:|
| chat_turn | 1 |
| planning_input | 0 |
| planning_task | 0 |
| planning_job | 0 |
| planning_candidate | 0 |
| production_plan | 0 |

这里非常关键。

```text
chat_turn.status = completed
```

只代表当前这轮聊天已经完成。

并不代表排程已经完成。

甚至此时排程任务都还没有创建。

---

## 四、用户点击【创建并开始排程】

> 源码定位　[chat.py · schedule_decision · 第 242 行](../../backend/app/chat.py#L242)　→　[planning/service.py · session · 第 71 行](../../backend/app/planning/service.py#L71)

浏览器发送：

```http
POST /api/v1/turns/M003/schedule
```

请求体：

```json
{
    "action": "run",
    "expected_revision": 0
}
```

代码路径：

```text
chat.py
    └── schedule_decision()
            ↓
planning/decisions.py
    └── decide()
```

实际源码：[planning/decisions.py · 第 72 行](../../backend/app/planning/decisions.py#L72)

首先进入写事务。

```python
with session(request, write=True) as store:
```

随后查询 M003 对应的聊天记录。

判断：

```text
M003 是不是当前用户的消息？

M003 有没有完成？

M003 是否包含排程建议？

这张建议卡片之前有没有被处理？

当前生效输入是否仍然是v1？
```

这里为什么要再次检查输入版本？

因为用户可能在上午9点生成卡片。

```text
09:00 用户收到基于v1的排程卡片
09:05 其他计划员修改了生产能力，产生v2
09:10 张三才点击创建并开始排程
```

如果直接拿原卡片计算，就可能使用已经过期的数据。

所以程序会检查：

```python
if version != p["version"]:
    raise Rejected(
        "生效输入已变化，请重新发起请求。"
    )
```

假设现在输入仍然是v1，检查通过。

---

## 五、为什么创建排程任务以前，先创建 planning_input？

> 源码定位　[scheduling/inputs.py · freeze · 第 49 行](../../backend/app/scheduling/inputs.py#L49)　→　[planning/store.py · planning_input · 第 56 行](../../backend/app/planning/store.py#L56)

这是生产排程中非常重要的设计。

实际源码：[planning/store.py · 第 45 行](../../backend/app/planning/store.py#L45)

```python
def bind(self, month, version):
```

程序读取当前月份版本：

```python
active = current(self.conn, params)
```

得到：

```text
active = 1
```

接下来读取输入数据：

```python
tables = read_version(
    self.conn,
    params,
    active
)
```

获得完整的四类生产数据。

然后执行：

```python
ref = self.machine.bind(
    freeze(month, active, tables)
)
```

最后将输入快照保存到 `planning_input`。

假设生成输入编号：

```text
I001
```

数据库：

| id | workspace_id | month | version | snapshot |
|---|---|---|---:|---|
| I001 | W001 | 2027-01-01 | 1 | 当时的完整生产数据 |

`snapshot` 内容简化如下：

```json
{
    "demand": [
        {"code": "A", "quantity": 300},
        {"code": "B", "quantity": 300},
        {"code": "C", "quantity": 200}
    ],
    "capacity": [
        {
            "code": "L1",
            "daily_capacity": 200,
            "products": ["A", "B"]
        },
        {
            "code": "L2",
            "daily_capacity": 150,
            "products": ["B", "C"]
        }
    ],
    "calendar": [
        {
            "work_date": "2027-01-04",
            "is_working": true
        },
        {
            "work_date": "2027-01-05",
            "is_working": true
        }
    ],
    "priority": [
        {"code": "A", "priority": "medium"},
        {"code": "B", "priority": "high"},
        {"code": "C", "priority": "low"}
    ]
}
```

这里省略了其他日期和记录字段。

为什么需要这份快照？

假设没有快照。

```text
09:00:00 需求优先策略读取L1=200
09:00:01 其他用户把L1修改成250
09:00:02 优先级优先策略读取L1=250
09:00:03 均衡生产策略读取L1=250
```

这样得到的三种方案根本无法公平比较。

有了 `planning_input`：

```text
                     I001
                L1=200、L2=150
                      │
          ┌───────────┼───────────┐
          ▼           ▼           ▼
       需求优先    优先级优先    均衡生产
```

即使计算期间有人修改了正式基础数据，这三个策略仍然使用同一份已经绑定的输入。

---

## 六、创建 planning_task T001

> 源码定位　[planning/machine.py · _create · 第 107 行](../../backend/app/planning/machine.py#L107)

进入：

[planning/decisions.py · 第 50 行](../../backend/app/planning/decisions.py#L50)

```python
def launch(store, task, cid, month, ref):
```

由于当前没有已有任务：

```python
if not task:
    task = m.start(
        month=month,
        input_id=ref
    )

    store.save(
        task,
        "start",
        actor=store.user,
        conversation=cid
    )
```

这里的：

```python
m = store.machine
```

就是你的排程业务状态机。

进入：

[planning/machine.py · 第 97 行](../../backend/app/planning/machine.py#L97)

状态机创建第一个 Task 对象。

```json
{
    "id": "T001",
    "revision": 1,
    "stage": "input_selection",
    "status": "waiting",
    "state": {
        "month": "2027-01",
        "input_id": "I001",
        "simulation": false,
        "generation": 0,
        "strategies": [
            "demand_first",
            "priority_first",
            "balanced"
        ],
        "candidate_ids": [],
        "selected_candidate_id": null,
        "plan_id": null,
        "pending": null,
        "last_error": null
    }
}
```

这里你需要把三个字段分开理解。

| 字段 | 当前值 | 含义 |
|---|---|---|
| stage | input_selection | 当前业务处于输入选择阶段 |
| status | waiting | 当前没有正在执行的操作 |
| state | JSON对象 | 继续执行排程需要的全部业务状态 |

此时：

```text
revision = 1
generation = 0
```

说明任务已经创建，但还没有成功生成过任何方案。

---

## 七、Machine 创建了任务，为什么还要调用 Store.save？

> 源码定位　[planning/store.py · load · 第 62 行](../../backend/app/planning/store.py#L62)　→　[planning/store.py · save · 第 178 行](../../backend/app/planning/store.py#L178)　→　[planning/machine.py · _save · 第 155 行](../../backend/app/planning/machine.py#L155)

这是你理解这个项目后端架构时非常重要的一个问题。

在 `Machine` 中，程序维护着一批内存对象。

可以简化理解为：

```python
self._tasks = {}

self._inputs = {}

self._rows = {}

self._labels = {}

self._plans = {}
```

当创建 T001 后：

```python
self._tasks = {
    "T001": task
}
```

但这里的数据存在当前 Python 对象中。

如果直接结束请求，下一次请求不能依赖这个对象还在。

所以需要：

```python
store.save(...)
```

将当前业务状态保存到 PostgreSQL。

它们的关系：

```text
Machine
    │
    │ 在内存中判断业务规则
    │ 生成新的Task状态
    ▼
Store.save()
    │
    │ 保存到数据库
    ▼
PostgreSQL
```

下一次用户再操作 T001 时：

```text
PostgreSQL
    │
    ▼
Store.load()
    │
    │ 恢复任务、输入、候选和当前计划
    ▼
Machine
    │
    ▼
继续进行业务状态流转
```

这就是为什么系统即使重启，之前的排程任务仍然可以继续运行。

---

## 八、第一次执行 Store.save 后，数据库有哪些变化？

> 源码定位　[planning/store.py · planning_task · 第 207 行](../../backend/app/planning/store.py#L207)　→　[planning/store.py · planning_conversation · 第 230 行](../../backend/app/planning/store.py#L230)　→　[planning/store.py · planning_history · 第 267 行](../../backend/app/planning/store.py#L267)　→　[planning/store.py · planning_outbox · 第 283 行](../../backend/app/planning/store.py#L283)

实际源码：[planning/store.py · 第 178 行](../../backend/app/planning/store.py#L178)

### 1. 新增 planning_task

| id | revision | stage | status |
|---|---:|---|---|
| T001 | 1 | input_selection | waiting |

### 2. 新增 planning_conversation

建立排程任务与聊天会话的关联。

| task_id | conversation_id |
|---|---|
| T001 | C001 |

### 3. 新增 planning_history

| task_id | revision | action | actor |
|---|---:|---|---|
| T001 | 1 | start | U001 |

`snapshot` 中保存当前完整任务状态及相关标签信息。

### 4. 新增 planning_outbox

| task_id | seq | kind | operation_id |
|---|---:|---|---|
| T001 | 1 | start | NULL |

此时没有 `pending`，还不需要创建策略作业。

---

## 九、用户明明只点击了一次，为什么还要执行第二次状态机操作？

> 源码定位　[planning/decisions.py · launch · 第 50 行](../../backend/app/planning/decisions.py#L50)

因为聊天中的按钮是：

> 创建并开始排程

它包含两个业务动作。

```text
第一次操作：创建任务

第二次操作：启动计算
```

所以创建完 T001 以后，`launch()` 还会继续执行：

```python
command = Command(
    task_id=task.id,
    expected_revision=task.revision,
    action="generate",
    confirmed=True
)
```

然后：

```python
store.save(
    m.resume(command),
    command.action,
    actor=store.user,
    conversation=cid
)
```

进入：

[planning/machine.py · 第 316 行](../../backend/app/planning/machine.py#L316)

```python
elif cmd.action in ("generate", "regenerate") and cmd.confirmed:

    op = Operation(
        kind=cmd.action,
        operation_id=uid(),
        generation=s.generation + 1
    )
```

第一次计算：

```text
generation = 0 + 1 = 1
```

假设生成：

```text
operation_id = OP001
```

此时任务状态变为：

```json
{
    "id": "T001",
    "revision": 2,
    "stage": "input_selection",
    "status": "running",
    "state": {
        "input_id": "I001",
        "generation": 0,
        "candidate_ids": [],
        "pending": {
            "kind": "generate",
            "operation_id": "OP001",
            "generation": 1,
            "attempt": 1
        }
    }
}
```

注意：

| 字段 | 值 |
|---|---:|
| state.generation | 0 |
| state.pending.generation | 1 |

当前正在计算第一轮，但是第一轮还没有计算完成。

所以 `state.generation` 仍然为0。

---

## 十、什么时候创建三条 planning_job？

> 源码定位　[planning/store.py · planning_job · 第 306 行](../../backend/app/planning/store.py#L306)　→　[planning/decisions.py · 第 178 行](../../backend/app/planning/decisions.py#L178)

仍然在 `Store.save()` 中。

核心代码：

```python
op = t.state.pending

if op and op.kind != "export":

    names = (
        (op.strategy,)
        if op.strategy
        else t.state.strategies
    )
```

当前存在：

```text
pending.kind = generate
```

并且：

```text
strategies = [
    demand_first,
    priority_first,
    balanced
]
```

因此会创建三条策略作业。

`planning_job`：

| task_id | task_revision | generation | operation_id | strategy | status | attempt |
|---|---:|---:|---|---|---|---:|
| T001 | 2 | 1 | OP001 | demand_first | queued | 0 |
| T001 | 2 | 1 | OP001 | priority_first | queued | 0 |
| T001 | 2 | 1 | OP001 | balanced | queued | 0 |

同步更新 `planning_history`：

| task_id | revision | action |
|---|---:|---|
| T001 | 1 | start |
| T001 | 2 | generate |

`planning_outbox`：

| task_id | seq | kind | operation_id | consumed_at |
|---|---:|---|---|---|
| T001 | 1 | start | NULL | NULL |
| T001 | 2 | generate | OP001 | NULL |

同时 M003 的 `schedule` 会更新：

```json
{
    "action": "start",
    "month": "2027-01",
    "version": 1,
    "task_id": "T001",
    "revision": 2,
    "handled": true,
    "decision": "run",
    "expected": 0
}
```

到这里，本次用户点击操作的数据库事务提交。

需要注意，r1 和 r2 在聊天创建路径中属于同一个事务的两次业务保存。其他连接通常直接看到 r2，在历史表中则能够看到 r1 和 r2。

---

## 十一、用户界面此时看到什么？

> 源码定位　[planning/router.py · progress · 第 52 行](../../backend/app/planning/router.py#L52)　→　[planning/router.py · events · 第 127 行](../../backend/app/planning/router.py#L127)

```text
┌──────────────────────────────────────────┐
│ 2027年1月生产排程                        │
│                                          │
│ 任务编号：T001       任务版本：r2        │
│ 输入快照：I001                           │
│                                          │
│ 当前状态：计算中                         │
│                                          │
│   需求优先       等待执行                │
│   优先级优先     等待执行                │
│   均衡生产       等待执行                │
│                                          │
│                     [取消任务]           │
└──────────────────────────────────────────┘
```

接下来，真正负责排程计算的 Worker 开始工作。

---

## 十二、排程 Worker 和前面处理聊天的 Worker 是同一个吗？

> 源码定位　[planning/dispatch.py · work · 第 146 行](../../backend/app/planning/dispatch.py#L146)

实际源码：[worker.py · 第 42 行](../../backend/app/worker.py#L42)

你的项目启动 Worker 进程后，里面会启动多个不同的执行线程。

```python
Thread(
    target=monitor,
    daemon=True
).start()
```

```python
Thread(
    target=work,
    daemon=True
).start()
```

```python
for slot in range(3):
    Thread(
        target=work,
        args=(f"{worker_id}/{slot}",),
        daemon=True
    ).start()
```

除此之外还会启动报告相关线程、心跳线程。

整体可以理解为：

```text
Worker 进程
    │
    ├── 主循环
    │     └── 处理聊天 chat_turn
    │
    ├── 排程协调线程
    │     └── 超时扫描、结果归并
    │
    ├── 排程执行线程0
    │     └── 领取一个 planning_job
    │
    ├── 排程执行线程1
    │     └── 领取一个 planning_job
    │
    ├── 排程执行线程2
    │     └── 领取一个 planning_job
    │
    ├── 外部引擎核查线程
    │
    ├── 报告协调线程
    │
    ├── 两个报告执行线程
    │
    └── 心跳线程
```

因此当前三个排程策略可以被三个执行线程并发领取。

---

## 十三、三个执行线程分别领取作业

> 源码定位　[planning/jobs.py · renew · 第 59 行](../../backend/app/planning/jobs.py#L59)

进入：

[planning/jobs.py · 第 21 行](../../backend/app/planning/jobs.py#L21)

```python
def claim(owner, task_id=None):
```

假设三个执行线程分别领取成功。

此时 `planning_job`：

| strategy | status | owner | attempt | lease_token |
|---|---|---|---:|---|
| demand_first | running | Worker/0 | 1 | LEASE001 |
| priority_first | running | Worker/1 | 1 | LEASE002 |
| balanced | running | Worker/2 | 1 | LEASE003 |

每个作业还会维护：

```text
started_at
heartbeat_at
lease_until
```

例如：

| 字段 | 值 |
|---|---|
| started_at | 09:10:00 |
| heartbeat_at | 09:10:00 |
| lease_until | 09:11:00 |

当前租约有效期是60秒。

也就是说，Worker/0 当前拥有执行 `demand_first` 的资格，需要在运行过程中持续维护租约。

这部分在场景07再详细展开。

---

## 十四、真正的排程算法在哪执行？

> 源码定位　[scheduling/solve.py · main · 第 12 行](../../backend/app/scheduling/solve.py#L12)　→　[scheduling/engine.py · schedule · 第 33 行](../../backend/app/scheduling/engine.py#L33)　→　[scheduling/validation.py · validate · 第 36 行](../../backend/app/scheduling/validation.py#L36)

进入：

[planning/dispatch.py · 第 21 行](../../backend/app/planning/dispatch.py#L21)

```python
def execute_job(job):
```

默认本地计算模式下，Worker 会组织单策略计算数据，并调用计算子进程。

```text
planning/dispatch.py
    ↓
scheduling/solve.py
    ↓
scheduling/inputs.py
    ↓
scheduling/engine.py
    ↓
scheduling/strategies.py
    ↓
scheduling/validation.py
```

例如需求优先策略收到：

```json
{
    "month": "2027-01",
    "version": 1,
    "strategy": "demand_first",
    "snapshot": {
        "demand": "...",
        "capacity": "...",
        "calendar": "...",
        "priority": "..."
    }
}
```

计算子进程只关心如何根据这一份输入得到排程结果。

不需要知道：

```text
当前聊天消息是不是M003
当前用户是不是张三
当前浏览器有没有关闭
```

它只负责计算。

---

## 十五、三个策略分别计算出什么结果？

> 源码定位　[scheduling/demo.py · example · 第 11 行](../../backend/app/scheduling/demo.py#L11)　→　[scheduling/strategies.py · demand_first · 第 74 行](../../backend/app/scheduling/strategies.py#L74)　→　[scheduling/strategies.py · priority_first · 第 78 行](../../backend/app/scheduling/strategies.py#L78)　→　[scheduling/strategies.py · balanced · 第 126 行](../../backend/app/scheduling/strategies.py#L126)

下面是你项目中实际离线排程样例的计算结果。

### 策略一：需求优先

| 日期 | 产线 | 产品 | 数量 |
|---|---|---|---:|
| 1月4日 | L1 | A | 150 |
| 1月4日 | L1 | B | 50 |
| 1月4日 | L2 | B | 50 |
| 1月4日 | L2 | C | 100 |
| 1月5日 | L1 | A | 150 |
| 1月5日 | L1 | B | 50 |
| 1月5日 | L2 | B | 50 |
| 1月5日 | L2 | C | 100 |

汇总：

| 产品 | 需求 | 排产 | 缺口 |
|---|---:|---:|---:|
| A | 300 | 300 | 0 |
| B | 300 | 200 | 100 |
| C | 200 | 200 | 0 |

---

### 策略二：优先级优先

| 日期 | 产线 | 产品 | 数量 |
|---|---|---|---:|
| 1月4日 | L1 | A | 150 |
| 1月4日 | L1 | B | 50 |
| 1月4日 | L2 | B | 100 |
| 1月4日 | L2 | C | 50 |
| 1月5日 | L1 | A | 150 |
| 1月5日 | L1 | B | 50 |
| 1月5日 | L2 | B | 100 |
| 1月5日 | L2 | C | 50 |

汇总：

| 产品 | 需求 | 排产 | 缺口 |
|---|---:|---:|---:|
| A | 300 | 300 | 0 |
| B | 300 | 300 | 0 |
| C | 200 | 100 | 100 |

因为产品 B 的优先级更高，所以它的需求得到了完整保障。

---

### 策略三：均衡生产

在当前这组数据中，均衡生产得到的生产明细与需求优先完全相同。

所以最终：

| 策略 | 排产总量 | 满足率 | 缺口 |
|---|---:|---:|---|
| demand_first | 700 | 87.5% | B缺100 |
| priority_first | 700 | 87.5% | C缺100 |
| balanced | 700 | 87.5% | B缺100 |

---

## 十六、第一个策略计算成功以后，会不会立刻更新 planning_task？

假设需求优先最先计算完成。

进入：

[planning/jobs.py · 第 84 行](../../backend/app/planning/jobs.py#L84)

```python
def settle(...):
```

程序保存当前作业的计算结果。

`planning_job`：

| strategy | status | result |
|---|---|---|
| demand_first | succeeded | 排产明细 |
| priority_first | running | NULL |
| balanced | running | NULL |

这个时候 `planning_task`：

```json
{
    "id": "T001",
    "revision": 2,
    "status": "running",
    "state": {
        "generation": 0,
        "pending": {
            "operation_id": "OP001",
            "generation": 1
        }
    }
}
```

仍然是 r2。

为什么？

因为当前只是其中一个策略计算完成。

整个 OP001 还没有完成归并。

用户可以看到：

```text
需求优先       ✓ 已完成
优先级优先     ● 计算中
均衡生产       ● 计算中
```

所以：

**单个 Job 状态变化并不要求整个排程任务的 revision 同步增加。**

---

## 十七、三个策略全部完成后，谁负责合并结果？

假设过了一会儿：

| strategy | status |
|---|---|
| demand_first | succeeded |
| priority_first | succeeded |
| balanced | succeeded |

进入协调线程：

[planning/dispatch.py · 第 76 行](../../backend/app/planning/dispatch.py#L76)

```python
def merge_ready(task_id=None):
```

这里使用到了：

```text
planning_outbox
```

核心 SQL：

```sql
SELECT
    e.task_id,
    e.operation_id,
    e.seq,
    t.user_id
FROM planning_outbox e
JOIN planning_task t
    ON t.id=e.task_id
   AND t.revision=e.seq
WHERE e.operation_id IS NOT NULL
  AND e.consumed_at IS NULL
  AND t.status='running'
```

同时还会检查：

```sql
AND EXISTS(
    SELECT FROM planning_job j
    WHERE j.operation_id=e.operation_id
)
```

以及：

```sql
AND NOT EXISTS(
    SELECT FROM planning_job j
    WHERE j.operation_id=e.operation_id
      AND j.status NOT IN ('succeeded','failed')
)
```

这几段代码什么意思？

系统正在寻找：

```text
一个尚未归并的操作
        ↓
对应任务仍然是running
        ↓
任务当前版本等于该操作提交时的版本
        ↓
这个操作存在策略作业
        ↓
所有策略作业都已经进入成功或失败终态
```

当前 OP001 正好满足条件。

所以协调线程获得：

```json
{
    "task_id": "T001",
    "operation_id": "OP001",
    "seq": 2
}
```

---

## 十八、为什么三个策略最终只生成两个候选？

> 源码定位　[planning/dispatch.py · 第 110 行](../../backend/app/planning/dispatch.py#L110)　→　[planning/machine.py · merge · 第 398 行](../../backend/app/planning/machine.py#L398)

协调线程读取 OP001 对应的三条策略结果。

随后会重新校验生产明细，并根据排产明细进行分组。

你当前项目中：

```python
grouped: dict[Rows, Candidate] = {}
```

假设：

```text
需求优先明细 = ROWS_A

优先级优先明细 = ROWS_B

均衡生产明细 = ROWS_A
```

合并后：

```text
ROWS_A
    ├── demand_first
    └── balanced

ROWS_B
    └── priority_first
```

最终形成两个候选。

```text
候选 CA
    ├── 需求优先
    └── 均衡生产

候选 CB
    └── 优先级优先
```

因此：

```text
3个 planning_job
```

最终可以对应：

```text
2个 planning_candidate
```

策略数量和候选数量并不一定相等。

---

## 十九、归并完成以后，排程任务发生什么变化？

> 源码定位　[planning/store.py · planning_candidate · 第 237 行](../../backend/app/planning/store.py#L237)

进入：

[planning/machine.py · 第 398 行](../../backend/app/planning/machine.py#L398)

```python
def merge(
    self,
    task_id,
    revision,
    operation_id,
    result
):
```

状态机检查：

```text
当前任务是不是T001？

当前修订号是不是r2？

pending.operation_id是不是OP001？

本次结果是否有效？
```

通过后生成新的 Task 状态。

```json
{
    "id": "T001",
    "revision": 3,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "month": "2027-01",
        "input_id": "I001",
        "simulation": false,
        "generation": 1,
        "candidate_ids": [
            "CA",
            "CB"
        ],
        "selected_candidate_id": null,
        "pending": null,
        "plan_id": null
    }
}
```

此时：

```text
generation 从0变为1

pending 从OP001变为NULL

stage 从input_selection变为plan_comparison

status 从running变为waiting
```

表示第一轮排程已经成功完成，等待用户进行方案选择。

---

## 二十、此时数据库完整状态是什么？

> 源码定位　[planning/store.py · planning_candidate · 第 237 行](../../backend/app/planning/store.py#L237)　→　[planning/store.py · planning_history · 第 267 行](../../backend/app/planning/store.py#L267)　→　[planning/store.py · planning_outbox · 第 283 行](../../backend/app/planning/store.py#L283)

### planning_task

| id | revision | stage | status | generation |
|---|---:|---|---|---:|
| T001 | 3 | plan_comparison | waiting | 1 |

其中 generation 位于 state JSON 内。

### planning_candidate

| task_id | id | input_id | generation | details |
|---|---|---|---:|---|
| T001 | CA | I001 | 1 | 需求优先和均衡生产明细 |
| T001 | CB | I001 | 1 | 优先级优先明细 |

### planning_history

| task_id | revision | action | actor |
|---|---:|---|---|
| T001 | 1 | start | U001 |
| T001 | 2 | generate | U001 |
| T001 | 3 | generation_ready | worker |

### planning_outbox

| task_id | seq | kind | operation_id | consumed_at |
|---|---:|---|---|---|
| T001 | 1 | start | NULL | NULL |
| T001 | 2 | generate | OP001 | 已消费时间 |
| T001 | 3 | generation_ready | NULL | NULL |

### planning_job

| operation_id | strategy | status | attempt |
|---|---|---|---:|
| OP001 | demand_first | succeeded | 1 |
| OP001 | priority_first | succeeded | 1 |
| OP001 | balanced | succeeded | 1 |

### production_plan

暂无记录。

因为用户还没有确认正式计划。

---

## 二十一、为什么用户看到的任务已经是 r3，但 M003 仍然记录 r2？

> 源码定位　[planning/router.py · read · 第 42 行](../../backend/app/planning/router.py#L42)　→　[planning/store.py · view · 第 130 行](../../backend/app/planning/store.py#L130)

注意之前执行排程卡片时，M003 保存的是：

```json
{
    "task_id": "T001",
    "revision": 2,
    "handled": true
}
```

但是后台归并以后：

```text
planning_task.revision = 3
```

后台归并更新的是排程任务，并不会要求之前的聊天消息永远跟着最新任务状态一起变化。

所以聊天界面需要根据：

```text
M003.schedule.task_id = T001
```

重新请求：

```http
GET /api/v1/tasks/T001
```

获取最新任务数据。

这也是你自己总结的那篇文档中非常重要的一个知识点。

```text
chat_turn.schedule
    └── 记录当时用户通过这条消息执行了什么操作

planning_task
    └── 记录当前排程业务最新执行到了哪里
```

---

## 二十二、最终用户界面

> 源码定位　[planning/store.py · view · 第 130 行](../../backend/app/planning/store.py#L130)　→　[planning/machine.py · allowed_actions · 第 184 行](../../backend/app/planning/machine.py#L184)

```text
┌────────────────────────────────────────────┐
│ 2027年1月生产排程            T001 · r3    │
│                                            │
│ 当前阶段：方案对比                         │
│ 当前状态：等待选择                         │
│                                            │
│ ┌────────────────────────────────────────┐ │
│ │ 方案A                                  │ │
│ │ 需求优先 + 均衡生产                    │ │
│ │ 排产数量：700件                        │ │
│ │ 满足率：87.5%                          │ │
│ │ 缺口：产品B缺100件                     │ │
│ │ [查看明细]      [选择方案A]            │ │
│ └────────────────────────────────────────┘ │
│                                            │
│ ┌────────────────────────────────────────┐ │
│ │ 方案B                                  │ │
│ │ 优先级优先                             │ │
│ │ 排产数量：700件                        │ │
│ │ 满足率：87.5%                          │ │
│ │ 缺口：产品C缺100件                     │ │
│ │ [查看明细]      [选择方案B]            │ │
│ └────────────────────────────────────────┘ │
│                                            │
│ [调整输入] [重新计算] [取消任务]           │
└────────────────────────────────────────────┘
```

张三看完两个方案以后，发现无论选择哪个方案，都会有100件缺口。

于是他暂时没有选择方案。

他准备尝试提高 L1 的生产能力。

接下来进入场景04。

---

<a id="scene4"></a>

# 场景04：将 L1 日产能提高到250件，然后重新试算

这个场景需要把之前的基础数据、修改草稿、聊天连续上下文、排程状态机、版本管理全部结合起来。

---

## 一、用户继续发送第四条消息

> 源码定位　[chat.py · submit · 第 134 行](../../backend/app/chat.py#L134)　→　[planning/assistant.py · linked_change · 第 62 行](../../backend/app/planning/assistant.py#L62)

张三在原来的会话 C001 中发送：

> 把L1日产能从200提高到250件，再试算一次。

为了对应当前规则支持的标准指令，可以输入：

> 把L1日产能改为250件并重新排程。

数据库 `chat_turn`：

| id | question | status |
|---|---|---|
| M001 | 查询一月基础数据 | completed |
| M002 | 打开生产能力页面定位L1 | completed |
| M003 | 生成一月生产计划 | completed |
| M004 | 把L1日产能改为250件并重新排程 | queued |

这里第一个问题就来了。

**用户这次没有说月份，也没有说排程任务编号，后端怎么知道他要修改的是之前的T001？**

---

## 二、schedule_ref 如何关联之前的任务？

> 源码定位　[chat.py · chat_turn · 第 201 行](../../backend/app/chat.py#L201)

实际源码：[chat.py · 第 184 行](../../backend/app/chat.py#L184)

```python
anchor = None

if data.schedule_ref:
    anchor = {
        **data.schedule_ref.model_dump(),
        "explicit": data.schedule_ref.model_dump()
    }
else:
    recent = (
        conn.execute(
            text("""
                SELECT p.id,p.revision
                FROM chat_turn t
                JOIN planning_task p
                    ON p.id=t.schedule->>'task_id'
                JOIN conversation c
                    ON c.id=t.conversation_id
                   AND c.owner_id=p.user_id
                WHERE t.conversation_id=:c
                  AND t.status='completed'
                ORDER BY t.created_at DESC
                LIMIT 1
            """),
            params,
        )
        .mappings()
        .first()
    )

    if recent:
        anchor = dict(recent)
```

这里有两种情况。

### 第一种：请求明确携带当前排程任务

```json
{
    "question": "把L1日产能改为250件并重新排程",
    "schedule_ref": {
        "id": "T001",
        "revision": 3
    }
}
```

后端直接获得关联任务信息。

### 第二种：请求没有携带排程任务

后端根据当前会话查找最近关联的排程任务。

```text
C001
    ↓
找到 M003
    ↓
M003.schedule.task_id = T001
    ↓
关联 planning_task
    ↓
读取当前最新revision = 3
```

这里拿到的是 `planning_task` 当前的 r3。

不会直接拿 M003 中当时保存的 r2 当作最新版本。

最终 M004 的 `schedule_ref` 可以是：

```json
{
    "id": "T001",
    "revision": 3
}
```

现在的关联关系：

```text
M003 ─────────────┐
                  │
                  ▼
                T001
                  ▲
                  │
M004 ─────────────┘
```

这两条不同的聊天消息，正在操作同一个排程任务。

---

## 三、Worker 如何判断这次需要修改约束？

> 源码定位　[planning/store.py · load · 第 62 行](../../backend/app/planning/store.py#L62)

进入：

```text
providers.stream()
    ↓
planning.assistant.intent()
    ↓
planning.assistant.offline()
    ↓
planning.assistant.propose()
```

当前指令涉及：

```text
修改L1日产能

重新排程
```

所以识别为：

```json
{
    "action": "change",
    "changes": [
        "L1日产能改为250件"
    ]
}
```

进入：

[planning/assistant.py · 第 121 行](../../backend/app/planning/assistant.py#L121)

首先恢复 T001。

```python
task = store.load(ref["id"]) if ref else None
```

后端从数据库读取：

```json
{
    "id": "T001",
    "revision": 3,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "input_id": "I001",
        "generation": 1,
        "candidate_ids": ["CA", "CB"]
    }
}
```

接下来检查：

```python
if task and task.revision != ref["revision"]:
    raise Rejected(
        "任务版本已变化。请刷新排程卡片，核对最新选择后再提问。"
    )
```

当前：

```text
schedule_ref.revision = 3

planning_task.revision = 3
```

版本一致，允许继续。

如果此时 T001 已经在计算中，或者已经确认成为正式计划，就不能直接按照当前路径修改它。

---

## 四、为什么要先生成一份 input_draft？

> 源码定位　[command_router.py · draft_command · 第 135 行](../../backend/app/command_router.py#L135)　→　[tools/executor.py · parse_calls · 第 148 行](../../backend/app/tools/executor.py#L148)　→　[inputs/drafts.py · preview · 第 30 行](../../backend/app/inputs/drafts.py#L30)

用户说：

> 把L1日产能改为250件并重新排程。

但用户可能只是想知道改成250以后会有什么结果。

如果直接更新：

```sql
UPDATE production_capacity
SET daily_capacity=250
```

就会提前改变整个工厂的正式生产数据。

所以当前项目首先生成一份约束草稿。

进入：

```text
planning/assistant.py
    ↓
command_router.draft_command()
    ↓
tools.executor.parse_calls()
    ↓
inputs.drafts.preview()
```

生成 D001。

数据库 `input_draft`：

| 字段 | 值 |
|---|---|
| id | D001 |
| turn_id | M004 |
| workspace_id | W001 |
| month | 2027-01-01 |
| base_version | 1 |
| status | pending |
| applied_version | NULL |
| expires_at | 草稿有效期截止时间 |

`changes` 字段简化示例：

```json
[
    {
        "kind": "capacity",
        "row_id": "L01",
        "target": "L1",
        "revision": 1,
        "before": {
            "daily_capacity": 200,
            "products": ["A", "B"]
        },
        "after": {
            "daily_capacity": 250,
            "products": ["A", "B"]
        }
    }
]
```

此时生产能力表：

| code | daily_capacity | revision |
|---|---:|---:|
| L1 | 200 | 1 |
| L2 | 150 | 1 |

**正式数据仍然是200。**

---

## 五、用户现在看到三个按钮

> 源码定位　[planning/decisions.py · Choice · 第 21 行](../../backend/app/planning/decisions.py#L21)　→　[planning/decisions.py · decide · 第 72 行](../../backend/app/planning/decisions.py#L72)

此时 M004 的聊天生成结束。

`chat_turn.schedule`：

```json
{
    "action": "change",
    "month": "2027-01",
    "version": 1,
    "task_id": "T001",
    "revision": 3,
    "handled": false
}
```

用户界面：

```text
┌──────────────────────────────────────────┐
│ 2027-01 · 排程助手                       │
│                                          │
│ 约束草稿 · 基于当前生效版本v1           │
│                                          │
│ 生产线       原日产能       新日产能     │
│ L1           200            250          │
│                                          │
│ [仅试算] [保存约束并重算] [放弃草稿]     │
└──────────────────────────────────────────┘
```

三个按钮分别对应三条完全不同的业务路径。

| 按钮 | action | 是否修改正式数据 | 是否计算 |
|---|---|---|---|
| 仅试算 | trial | 否 | 是 |
| 保存约束并重算 | apply | 是 | 是 |
| 放弃草稿 | discard | 否 | 否 |

张三现在还不确定提高产能是否有效。

所以先点击【仅试算】。

---

## 六、点击【仅试算】以后，数据到底修改到哪里了？

> 源码定位　[inputs/versions.py · read_version · 第 30 行](../../backend/app/inputs/versions.py#L30)

发送请求：

```http
POST /api/v1/turns/M004/schedule
```

```json
{
    "action": "trial",
    "expected_revision": 3
}
```

进入：

[planning/decisions.py · 第 27 行](../../backend/app/planning/decisions.py#L27)

```python
def bind_trial(
    store,
    month,
    version,
    draft,
    tid
):
```

首先读取当前v1数据。

```python
tables = read_version(
    store.conn,
    params,
    version
)
```

此时 Python 内存中的数据：

```python
tables = {
    "capacity": [
        {
            "id": "L01",
            "code": "L1",
            "daily_capacity": 200,
            "revision": 1
        },
        {
            "id": "L02",
            "code": "L2",
            "daily_capacity": 150,
            "revision": 1
        }
    ]
}
```

接下来程序遍历草稿。

核心代码：

```python
for change in (draft or {}).get("changes", []):

    item = next(
        (
            r for r in tables[change["kind"]]
            if str(r["id"]) == change["row_id"]
        ),
        None
    )
```

找到 L01。

然后检查：

```python
if not item or item["revision"] != change["revision"]:
    raise Rejected(
        "草稿引用的记录已变化，请重新生成。"
    )
```

检查通过后：

```python
item.update(change["after"])
```

这一行非常重要。

执行完：

```python
item.update(change["after"])
```

Python 内存中的数据变为：

```python
{
    "id": "L01",
    "code": "L1",
    "daily_capacity": 250,
    "revision": 1
}
```

注意这里修改的是刚才读取出来的那份 Python 数据对象。

此时没有对 `production_capacity` 执行更新 SQL。

---

## 七、内存修改完成以后，为什么还要保存 planning_input？

> 源码定位　[planning/decisions.py · planning_input · 第 37 行](../../backend/app/planning/decisions.py#L37)　→　[planning/machine.py · bind · 第 78 行](../../backend/app/planning/machine.py#L78)

因为真正执行计算的是后续 Worker。

当前 API 请求执行结束后，刚才的 Python 对象就不能作为长期任务依据。

所以必须将修改后的试算输入保存到数据库。

```python
ref = store.machine.bind(
    freeze(month, version, tables),
    simulation=True
)
```

随后：

```sql
INSERT INTO planning_input(
    workspace_id,
    id,
    month,
    version,
    snapshot,
    source_turn
)
VALUES(...)
```

假设生成试算输入：

```text
trial-I002
```

此时 `planning_input`：

| id | version | snapshot中的L1产能 | source_turn |
|---|---:|---:|---|
| I001 | 1 | 200 | NULL |
| trial-I002 | 1 | 250 | M004 |

你会发现一个非常有意思的情况。

**两份输入的 version 都是1，但里面的生产能力不一样。**

原因是：

```text
I001
    └── 正式v1输入

trial-I002
    └── 基于正式v1叠加D001形成的试算输入
```

当前正式基础数据仍然是v1。

试算没有产生正式v2。

---

## 八、试算是否需要创建一个新的 planning_task？

当前 M004 已经关联了 T001。

因此这次继续使用 T001。

回到：

[planning/decisions.py · 第 50 行](../../backend/app/planning/decisions.py#L50)

```python
elif ref:
    action = (
        "update_input"
        if task.stage == "input_selection"
        else "adjust_input"
    )
```

此时 T001 正处于：

```text
plan_comparison
```

所以执行：

```text
adjust_input
```

进入状态机：

[planning/machine.py · 第 289 行](../../backend/app/planning/machine.py#L289)

```python
def _change_input(...):
```

核心操作：

```python
return self._save(
    t,
    Stage.INPUT_SELECTION,
    Status.WAITING,
    input_id=ref,
    simulation=bool(
        ref and ref.startswith("trial-")
    ),
    candidate_ids=(),
    failed_strategies=(),
    selected_candidate_id=None,
    expected_plan_id=None
)
```

执行之前：

```json
{
    "revision": 3,
    "stage": "plan_comparison",
    "state": {
        "input_id": "I001",
        "generation": 1,
        "simulation": false,
        "candidate_ids": ["CA", "CB"]
    }
}
```

执行以后：

```json
{
    "revision": 4,
    "stage": "input_selection",
    "status": "waiting",
    "state": {
        "input_id": "trial-I002",
        "generation": 1,
        "simulation": true,
        "candidate_ids": [],
        "selected_candidate_id": null
    }
}
```

---

## 九、原来的 CA、CB 被删除了吗？

> 源码定位　[planning/store.py · planning_candidate · 第 237 行](../../backend/app/planning/store.py#L237)　→　[planning/store.py · planning_history · 第 267 行](../../backend/app/planning/store.py#L267)

没有。

刚才执行的是：

```python
candidate_ids=()
```

它清空的是当前任务引用的活动候选方案。

原来的 `planning_candidate` 表中仍然有：

| task_id | id | input_id | generation |
|---|---|---|---:|
| T001 | CA | I001 | 1 |
| T001 | CB | I001 | 1 |

原来的 `planning_history` 中：

| revision | action | candidate_ids |
|---:|---|---|
| 3 | generation_ready | CA、CB |
| 4 | adjust_input | 空 |

所以后面用户仍然可以：

- 查看第一轮历史排程。
- 比较旧版本和新版本。
- 基于旧候选生成报告。
- 从历史版本创建分支。

**旧方案退出了当前活动状态，但仍然作为历史事实保存。**

---

## 十、启动第二轮计算

> 源码定位　[planning/machine.py · _launch · 第 316 行](../../backend/app/planning/machine.py#L316)　→　[planning/store.py · planning_job · 第 306 行](../../backend/app/planning/store.py#L306)

完成 `adjust_input` 后，T001 已经回到输入选择阶段。

接下来：

```python
command = Command(
    task_id="T001",
    expected_revision=4,
    action="generate",
    confirmed=True
)
```

为什么这里是 `generate`，而没有使用 `regenerate`？

因为系统前一步已经切换了输入，并回到了 `input_selection`。

所以这次走重新启动生成的路径。

此时：

```text
generation = 1 + 1 = 2
```

创建：

```text
operation_id = OP002
```

T001 变为：

```json
{
    "id": "T001",
    "revision": 5,
    "stage": "input_selection",
    "status": "running",
    "state": {
        "input_id": "trial-I002",
        "simulation": true,
        "generation": 1,
        "pending": {
            "kind": "generate",
            "operation_id": "OP002",
            "generation": 2
        }
    }
}
```

数据库 `planning_job`：

| task_id | generation | operation_id | strategy | status |
|---|---:|---|---|---|
| T001 | 1 | OP001 | demand_first | succeeded |
| T001 | 1 | OP001 | priority_first | succeeded |
| T001 | 1 | OP001 | balanced | succeeded |
| T001 | 2 | OP002 | demand_first | queued |
| T001 | 2 | OP002 | priority_first | queued |
| T001 | 2 | OP002 | balanced | queued |

原来的三个 Job 没有被覆盖。

第二轮新增三个 Job。

因此当前数据库中一共有六条排程作业。

---

## 十一、第二轮试算完成

> 源码定位　[planning/dispatch.py · merge_ready · 第 76 行](../../backend/app/planning/dispatch.py#L76)　→　[planning/machine.py · merge · 第 398 行](../../backend/app/planning/machine.py#L398)

经过和场景03相同的 Worker 计算、校验、归并流程。

得到：

```text
L1 日产能 = 250
L2 日产能 = 150

总产能 = (250 + 150) × 2
       = 800
```

实际计算结果：

| 日期 | 产线 | 产品 | 数量 |
|---|---|---|---:|
| 1月4日 | L1 | A | 150 |
| 1月4日 | L1 | B | 100 |
| 1月4日 | L2 | B | 50 |
| 1月4日 | L2 | C | 100 |
| 1月5日 | L1 | A | 150 |
| 1月5日 | L1 | B | 100 |
| 1月5日 | L2 | B | 50 |
| 1月5日 | L2 | C | 100 |

三个策略得到的结果完全一致。

所以只生成一个新的候选：

```text
CC
```

此时 `planning_candidate`：

| task_id | id | input_id | generation |
|---|---|---|---:|
| T001 | CA | I001 | 1 |
| T001 | CB | I001 | 1 |
| T001 | CC | trial-I002 | 2 |

`planning_task`：

```json
{
    "id": "T001",
    "revision": 6,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "input_id": "trial-I002",
        "simulation": true,
        "generation": 2,
        "candidate_ids": ["CC"],
        "pending": null
    }
}
```

用户看到：

```text
┌──────────────────────────────────────────┐
│ 私有试算 · 未修改生效数据                │
│                                          │
│ L1：200 → 250                            │
│                                          │
│ 需求数量：800件                          │
│ 排产数量：800件                          │
│ 满足率：100%                             │
│ 缺口：0件                                │
│                                          │
│ 当前为私有试算，不能直接确认正式计划。    │
│                                          │
│ [保存约束并重算]      [放弃草稿]         │
└──────────────────────────────────────────┘
```

---

## 十二、现在整个系统中到底有几个不同的产能值？

> 源码定位　[planning/store.py · view · 第 130 行](../../backend/app/planning/store.py#L130)　→　[inputs/drafts.py · card · 第 84 行](../../backend/app/inputs/drafts.py#L84)

| 数据位置 | L1日产能 |
|---|---:|
| production_capacity 正式业务表 | 200 |
| 当前生效输入v1 | 200 |
| planning_input I001 | 200 |
| input_draft D001.before | 200 |
| input_draft D001.after | 250 |
| planning_input trial-I002 | 250 |
| 第二轮排程使用的产能 | 250 |

所以其他用户此时打开生产能力页面，看到的仍然是200。

张三的试算不会直接修改其他计划员使用的正式生产数据。

---

## 十三、用户满意试算结果，点击【保存约束并重算】

> 源码定位　[planning/decisions.py · 第 86 行](../../backend/app/planning/decisions.py#L86)

现在张三已经确定250件是可行的。

于是点击：

```text
保存约束并重算
```

请求：

```http
POST /api/v1/turns/M004/schedule
```

```json
{
    "action": "apply",
    "expected_revision": 6
}
```

这里又有一个问题。

**M004 不是已经执行过一次 trial 了吗？为什么还能再执行一次 apply？**

实际源码：[planning/decisions.py · 第 72 行](../../backend/app/planning/decisions.py#L72)

```python
promoting = (
    p.get("decision") == "trial"
    and data.action in ("apply", "discard")
)
```

前一次：

```text
decision = trial
```

本次：

```text
action = apply
```

因此：

```text
promoting = True
```

程序专门允许以下操作：

```text
先试算
    ↓
再保存

或者

先试算
    ↓
再放弃
```

但是还要验证：

```python
if promoting and (
    not task
    or not task.state.simulation
    or task.state.input_id != p.get("trial_id")
):
    raise Rejected(
        "试算已被替换，请核对最新任务。"
    )
```

为什么？

因为张三可能已经在另一个窗口进行新的试算。

旧草稿不应该直接覆盖新的试算结果。

---

## 十四、正式修改生产数据

> 源码定位　[planning/decisions.py · 第 142 行](../../backend/app/planning/decisions.py#L142)　→　[inputs/drafts.py · 第 154 行](../../backend/app/inputs/drafts.py#L154)　→　[inputs/versions.py · baseline · 第 66 行](../../backend/app/inputs/versions.py#L66)　→　[inputs/service.py · mutate · 第 50 行](../../backend/app/inputs/service.py#L50)　→　[inputs/versions.py · capture · 第 44 行](../../backend/app/inputs/versions.py#L44)

检查通过后，系统首先更新草稿。

```sql
UPDATE input_draft
SET status='applied',
    decided_at=now(),
    applied_version=2
WHERE id='D001'
  AND status='pending'
```

然后进入：

[inputs/drafts.py · 第 175 行](../../backend/app/inputs/drafts.py#L175)

```python
def apply_changes(...):
```

第一步：

```python
version = baseline(conn, params)
```

还记得场景01中讲过，最初数据库中可能没有实际的 v1 快照吗？

现在终于需要把它保存下来了。

### 第一步：保存修改前的v1

`input_version`：

| version | source | L1日产能 |
|---:|---|---:|
| 1 | initial | 200 |

### 第二步：真正修改生产能力表

调用：

```python
mutate(
    conn,
    params,
    kind,
    record,
    UUID(item["row_id"]),
    item["revision"]
)
```

`production_capacity`：

修改前：

| code | daily_capacity | revision |
|---|---:|---:|
| L1 | 200 | 1 |

修改后：

| code | daily_capacity | revision |
|---|---:|---:|
| L1 | 250 | 2 |

### 第三步：保存修改后的v2

```python
capture(
    conn,
    params,
    version + 1,
    "assistant",
    user,
    draft_id
)
```

最终 `input_version`：

| version | source | draft_id | L1日产能 |
|---:|---|---|---:|
| 1 | initial | NULL | 200 |
| 2 | assistant | D001 | 250 |

到这里，L1 日产能才正式从200变成250。

以上修改与本次保存重算的任务提交处于同一个写事务中。

---

## 十五、为什么已经试算过了，还需要重新计算？

> 源码定位　[planning/decisions.py · launch · 第 50 行](../../backend/app/planning/decisions.py#L50)　→　[planning/store.py · bind · 第 45 行](../../backend/app/planning/store.py#L45)

因为之前的 CC 对应：

```text
trial-I002
```

它属于私有试算输入。

正式保存以后，系统需要绑定新的生效输入。

假设生成：

```text
I003
```

此时 `planning_input`：

| id | version | L1日产能 | 类型 |
|---|---:|---:|---|
| I001 | 1 | 200 | 原正式输入 |
| trial-I002 | 1 | 250 | 私有试算 |
| I003 | 2 | 250 | 新正式输入 |

虽然 `trial-I002` 和 `I003` 中的生产能力都是250，但它们有不同的业务来源和确认资格。

因此继续执行：

```text
T001 r6
    ↓
adjust_input
    ↓
T001 r7
    ↓
generate
    ↓
T001 r8
    ↓
Worker计算
    ↓
T001 r9
```

第三轮：

```text
operation_id = OP003
generation = 3
```

新增三个策略作业。

最终新的正式输入候选编号：

```text
CD
```

此时：

```json
{
    "id": "T001",
    "revision": 9,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "input_id": "I003",
        "simulation": false,
        "generation": 3,
        "candidate_ids": ["CD"],
        "selected_candidate_id": null,
        "pending": null
    }
}
```

---

## 十六、场景04结束后，整个任务历史

> 源码定位　[planning/router.py · history · 第 170 行](../../backend/app/planning/router.py#L170)　→　[planning/store.py · planning_history · 第 267 行](../../backend/app/planning/store.py#L267)

| revision | action | generation | input_id | 含义 |
|---:|---|---:|---|---|
| 1 | start | 0 | I001 | 创建任务 |
| 2 | generate | 0 | I001 | 第一轮开始 |
| 3 | generation_ready | 1 | I001 | 第一轮完成 |
| 4 | adjust_input | 1 | trial-I002 | 切换试算输入 |
| 5 | generate | 1 | trial-I002 | 第二轮开始 |
| 6 | generation_ready | 2 | trial-I002 | 试算完成 |
| 7 | adjust_input | 2 | I003 | 切换正式v2 |
| 8 | generate | 2 | I003 | 第三轮开始 |
| 9 | generation_ready | 3 | I003 | 正式输入计算完成 |

当前数据库：

```text
1个 conversation

4条 chat_turn

1个 planning_task

3份 planning_input

3次排程操作

9条 planning_job

4个 planning_candidate

9条 planning_history

2个正式基础数据版本

0个正式生产计划
```

注意最后一行。

**生产基础数据已经正式修改成功，生产计划仍然没有正式确认。**

---

<a id="scene5"></a>

# 场景05：用户选择方案并确认正式生产计划

现在张三已经看到：

```text
总需求800件
计划排产800件
需求缺口0件
```

于是准备确认正式生产计划。

---

## 一、点击【查看明细】和【选择方案】有什么区别？

> 源码定位　[planning/machine.py · allowed_actions · 第 184 行](../../backend/app/planning/machine.py#L184)　→　[planning/store.py · view · 第 130 行](../../backend/app/planning/store.py#L130)　→　[Comparison.vue · 第 72 行](../../web/src/Comparison.vue#L72)

用户当前看到：

```text
┌──────────────────────────────────────┐
│ 方案A                                │
│                                      │
│ 需求优先 + 优先级优先 + 均衡生产     │
│                                      │
│ 排产：800件                          │
│ 满足率：100%                         │
│ 利用率：100%                         │
│ 缺口：0件                            │
│                                      │
│ [查看明细]         [选择方案A]       │
└──────────────────────────────────────┘
```

如果张三只是点击【查看明细】，查看的是候选 CD 的日期、产线和产品分配。

数据库：

```text
planning_task.revision = 9

selected_candidate_id = NULL
```

当张三点击【选择方案A】，才会真正提交一次任务状态变更。

---

## 二、点击选择方案，发送 select 命令

> 源码定位　[planning/router.py · advance · 第 185 行](../../backend/app/planning/router.py#L185)　→　[planning/service.py · resume · 第 99 行](../../backend/app/planning/service.py#L99)　→　[planning/machine.py · resume · 第 222 行](../../backend/app/planning/machine.py#L222)　→　[Planning.vue · 第 241 行](../../web/src/Planning.vue#L241)

```http
POST /api/v1/tasks/T001/resume
```

```json
{
    "conversation_id": "C001",
    "expected_revision": 9,
    "action": "select",
    "candidate_id": "CD"
}
```

代码进入：

```text
planning/router.py
    └── advance()
            ↓
planning/service.py
    └── execute()
            ↓
planning/service.py
    └── resume()
            ↓
planning/machine.py
    └── resume()
```

实际源码：[planning/service.py · 第 165 行](../../backend/app/planning/service.py#L165)

首先加载任务并进行版本检查。

```python
t = store.load(
    tid,
    ...,
    lock=True
)
```

```python
if t.revision != body.expected_revision:
    raise Rejected(
        "任务版本已变化，请重新读取"
    )
```

当前请求携带：

```text
expected_revision = 9
```

数据库：

```text
revision = 9
```

检查通过。

状态机接下来会确认 CD 属于当前任务、当前轮次，并且存在有效的候选明细。

---

## 三、选择方案后，数据库发生什么变化？

> 源码定位　[planning/machine.py · resume · 第 222 行](../../backend/app/planning/machine.py#L222)　→　[planning/store.py · 第 221 行](../../backend/app/planning/store.py#L221)

修改前：

```json
{
    "revision": 9,
    "state": {
        "candidate_ids": ["CD"],
        "selected_candidate_id": null,
        "plan_id": null
    }
}
```

修改后：

```json
{
    "revision": 10,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "candidate_ids": ["CD"],
        "selected_candidate_id": "CD",
        "expected_plan_id": null,
        "plan_id": null,
        "generation": 3
    }
}
```

此时 `planning_history` 新增：

| task_id | revision | action |
|---|---:|---|
| T001 | 10 | select |

但是 `production_plan` 表仍然没有记录。

用户只是选择方案，还没有正式确认。

---

## 四、为什么用户选择候选以后，还要生成 review_token？

> 源码定位　[planning/store.py · 第 221 行](../../backend/app/planning/store.py#L221)　→　[planning/service.py · resume · 第 99 行](../../backend/app/planning/service.py#L99)

实际源码：[planning/store.py · 第 222 行](../../backend/app/planning/store.py#L222)

```python
if action == "select":
    self.conn.execute(
        text("""
            UPDATE planning_task
            SET review_token=gen_random_uuid(),
                review_until=clock_timestamp()
                             + interval '15 minutes'
            WHERE id=:t
        """),
        params,
    )
```

假设张三在：

```text
09:30:00
```

选择了 CD。

数据库中会维护：

| 字段 | 值 |
|---|---|
| review_token | REVIEW001 |
| review_until | 09:45:00 |

这个凭证代表张三已经对当前候选进行了一次选择和核对准备。

假设：

```text
09:30 张三选择方案CD
10:30 张三才回来点击确认
```

这时凭证已经过期。

后端会要求重新选择和核对方案。

这样可以避免用户长时间停留在过期的确认界面中，直接提交旧选择。

---

## 五、为什么试算候选 CC 不能正式确认？

> 源码定位　[planning/store.py · view · 第 130 行](../../backend/app/planning/store.py#L130)

实际源码：[planning/machine.py · 第 184 行](../../backend/app/planning/machine.py#L184)

```python
if (
    s.selected_candidate_id
    and not s.simulation
    and self._plans.get(s.month or "")
        == s.expected_plan_id
):
    actions.add("confirm")
```

这里至少需要满足：

```text
已经选择候选

当前不是试算

当前正式计划没有发生预期之外的变化
```

对于之前的 CC：

```json
{
    "simulation": true
}
```

因此：

```python
not s.simulation
```

等于 false。

不会获得 `confirm` 动作。

对于现在的 CD：

```json
{
    "simulation": false
}
```

满足正式确认的输入要求。

---

## 六、用户点击【确认写入正式计划】

界面出现：

```text
┌─────────────────────────────────────┐
│ 核对正式生产计划                    │
│                                     │
│ 计划月份：2027年1月                 │
│ 当前方案：CD                        │
│ 使用输入：v2                        │
│ 需求：800件                         │
│ 排产：800件                         │
│ 缺口：0件                           │
│                                     │
│ [返回检查]     [确认写入正式计划]    │
└─────────────────────────────────────┘
```

用户点击确认后：

```http
POST /api/v1/tasks/T001/resume
```

```json
{
    "conversation_id": "C001",
    "expected_revision": 10,
    "action": "confirm",
    "candidate_id": "CD",
    "confirmed": true,
    "review_token": "REVIEW001",
    "accept_gap": false,
    "accept_replacement": false
}
```

进入：

[planning/service.py · 第 99 行](../../backend/app/planning/service.py#L99)

首先检查：

```text
用户是否具有 tasks.confirm？

当前任务版本是不是r10？

review_token是否匹配？

review_until是否仍然有效？
```

然后进入：

[planning/machine.py · 第 339 行](../../backend/app/planning/machine.py#L339)

```python
def _confirm(self, t, cmd):
```

---

## 七、正式确认时为什么还要重新校验排程结果？

> 源码定位　[planning/machine.py · _confirm · 第 339 行](../../backend/app/planning/machine.py#L339)　→　[scheduling/validation.py · validate · 第 36 行](../../backend/app/scheduling/validation.py#L36)

关键代码：

```python
data = self._input(s.input_id)

metrics = validate(
    data,
    self._rows[t.id, cmd.candidate_id]
)
```

后端重新读取当前候选明细及输入数据，进行排程合法性校验。

接下来判断：

```python
if metrics.shortage and not cmd.accept_gap:
    raise Rejected(
        f"请明确接受 {metrics.shortage} 件缺口"
    )
```

假设张三之前选择的是第一轮缺100件的方案，而且当时该输入仍然有效。

那就需要明确勾选：

```text
☑ 接受100件未满足需求
```

否则后端拒绝确认。

还有：

```python
if s.expected_plan_id and not cmd.accept_replacement:
    raise Rejected(
        "请明确接受替换已有计划"
    )
```

假设当前工厂这个月已经有正式计划。

用户必须明确确认是否替换。

当前首次正式确认：

```text
缺口 = 0

已有正式计划 = 无
```

因此可以通过。

---

## 八、真正生成 production_plan

> 源码定位　[planning/machine.py · _confirm · 第 339 行](../../backend/app/planning/machine.py#L339)　→　[planning/store.py · production_plan · 第 255 行](../../backend/app/planning/store.py#L255)

状态机生成计划编号：

```python
plan = uid()
```

假设：

```text
P001
```

随后：

```python
saved = self._save(
    t,
    Stage.PLAN_CONFIRMED,
    Status.WAITING,
    plan_id=plan
)
```

`planning_task` 更新为：

```json
{
    "id": "T001",
    "revision": 11,
    "stage": "plan_confirmed",
    "status": "waiting",
    "state": {
        "input_id": "I003",
        "generation": 3,
        "selected_candidate_id": "CD",
        "plan_id": "P001",
        "report_id": null,
        "pending": null
    }
}
```

接下来进入 `Store.save()`，真正新增正式计划。

`production_plan`：

| id | task_id | workspace_id | month | version | candidate_id | current_plan |
|---|---|---|---|---:|---|---|
| P001 | T001 | W001 | 2027-01-01 | 1 | CD | true |

---

## 九、正式计划的生产明细存在哪里？

> 源码定位　[planning/store.py · planning_candidate · 第 237 行](../../backend/app/planning/store.py#L237)　→　[planning/store.py · production_plan · 第 255 行](../../backend/app/planning/store.py#L255)

你会发现 `production_plan` 表没有直接存储：

```text
1月4日 L1 生产A 150件
1月4日 L1 生产B 100件
……
```

那这些明细在哪里？

在 `planning_candidate.details`。

查询关系：

```text
production_plan
    │
    │ task_id = T001
    │ candidate_id = CD
    ▼
planning_candidate
    │
    ├── details
    │     └── 具体生产明细
    │
    └── input_id = I003
            │
            ▼
       planning_input
            └── 当时的生产输入快照
```

因此可以通过以下 SQL 查询正式计划的来源：

```sql
SELECT
    p.id,
    p.version,
    p.current_plan,
    c.input_id,
    c.generation,
    c.details
FROM production_plan p
JOIN planning_candidate c
    ON c.task_id = p.task_id
   AND c.id = p.candidate_id
WHERE p.id = 'P001';
```

这样就能从正式计划追溯到：

```text
哪一次任务
哪一轮排程
使用哪份输入
选中了哪个候选
具体排产明细是什么
```

---

## 十、为什么正式计划已经生成，任务还是 waiting？

> 源码定位　[planning/machine.py · allowed_actions · 第 184 行](../../backend/app/planning/machine.py#L184)　→　[planning/models.py · 第 28 行](../../backend/app/planning/models.py#L28)

当前状态：

```text
stage = plan_confirmed

status = waiting
```

因为系统还在等待用户决定下一步。

```text
正式计划已经确认
        │
        ├── 点击结束任务
        │       └── plan_confirmed + completed
        │
        └── 点击生成报告
                └── plan_confirmed + running
```

正式计划已经生效。

但整个排程工作流还可以继续执行报告生成。

---

<a id="scene6"></a>

# 场景06：选择调整前的试算作基准，生成对比报告并导出 Excel、PDF

张三在场景05确认了 2027 年 1 月的第一份正式计划 P001。800 件需求已经排完，生产经理问：

> 产品 C 在 L2 上生产，为什么提高 L1 的日产能，原来缺的 100 件 C 就能排出来了？

张三在原会话继续发送第五条消息 M005：

> 生成2027年1月份的生产排程报告，和之前的方案进行对比。

**这次要找的是调整前「产品 C 缺 100 件」的那份排程。** 张三记得当时 L1 每天能做 200 件，优先保证了产品 B。凭这两条业务信息，他就可以在卡片中找回基准，无须记住候选编号。

本节先跟着张三在聊天卡片上操作，再看后端怎样恢复历史排程、计算差异和生成文件。聊天卡片实际提交 PDF。为讲清 Excel 和 PDF 两个文件如何异步生成，第五节另列后端双格式请求。

---

## 一、发送 M005 后，为什么还要选择来源？

> 源码定位　[providers.py · 报告分支](../../backend/app/providers.py#L69) → [assistant.py · offline](../../backend/app/reports/assistant.py#L63) → [propose](../../backend/app/reports/assistant.py#L211) → [resolve](../../backend/app/reports/assistant.py#L104)

聊天 Worker 领取 M005 后，`providers.stream()` 检查报告意图、生成权限和页面编辑状态。以本地规则为例，这句话里有三个影响选择的词：

| 张三说的话 | 后端如何处理 |
|---|---|
| 生成……报告 | `action = "create"`，准备一张新建报告卡片 |
| 对比 | `comparison = true`，默认勾选对比 |
| 方案 | `source = "candidate"`，尝试在当月候选中定位目标 |

这里有一个容易忽略的细节。张三说了“之前的方案”，没有指定哪一轮、哪个方案，也没有明确说目标是正式计划。当月有多个候选，`resolve()` 无法唯一确定目标，也无法确定基准。按本例的原话和数据，卡片的 `target`、`baseline` 都为空。助手提示：

> 未能唯一确定目标或对比基准，请在卡片选择对应版本。尚未生成文件。

[propose() 将卡片写入 chat_turn.report](../../backend/app/reports/assistant.py#L309)。此时 M005 已有报告提议，还没有创建 `report_run` 或文件作业。即使其他问法能预选目标，张三也可以在提交前更换来源。

---

## 二、张三怎么知道应该选第一轮方案 B？

> 源码定位　[ReportCard.vue · 目标和基准](../../web/src/ReportCard.vue#L189) → [ReportSourcePicker.vue · 来源标题和策略](../../web/src/ReportSourcePicker.vue#L61) → [排程摘要](../../web/src/ReportSourcePicker.vue#L125)

### 第一步，选调整后的正式计划作为目标

张三展开「目标来源」，找到 **2027-01 · 正式计划第 1 版（当前）**。他核对 L1 日产能为 250 件、已排 800 件、无缺口，确认这是刚刚保存的结果。

卡片显示的“需求优先、优先级优先、均衡生产 得到相同排程”表示三种策略生成了相同的排产明细，系统将它们合并为一个方案。800 件只计算一次。

### 第二步，展开「基准来源」，先按产能排除调整后的结果

保持勾选「对比试算或正式计划（目标减基准）」。基准列表会排除已选目标。下面按卡片中的关键信息整理了本例剩余的四项。它们都属于 2027 年 1 月，需求均为 800 件，开工 2 天，L2 日产能均为 150 件。

| 基准列表中的来源 | 策略 | L1 日产能 | 已排 | 缺口 |
|---|---|---:|---:|---|
| 候选试算 · 第 3 轮方案 A | 三种策略得到相同排程 | 250 件 | 800 件 | 无缺口 |
| 私有试算 · 第 2 轮方案 A | 三种策略得到相同排程 | 250 件 | 800 件 | 无缺口 |
| 候选试算 · 第 1 轮方案 A | 需求优先、均衡生产得到相同排程 | 200 件 | 700 件 | 产品 B 缺 100 件 |
| **候选试算 · 第 1 轮方案 B** | **优先级优先** | **200 件** | **700 件** | **产品 C 缺 100 件** |

最近的两次计算都已经把 L1 提高到每天 250 件。选它们作基准，报告中的排产量变化和缺口变化都会是 0 件。张三要看提产前的情况，因此只剩第一轮的两项。

### 第三步，看清缺的是哪种产品

第一轮的两个方案都缺 100 件。回看场景03的排产明细，就能看出总量相同的两份方案会给经理完全不同的答案。

| 第一轮 | 产品 A 排产 / 需求 | 产品 B 排产 / 需求 | 产品 C 排产 / 需求 | 与正式计划对比时，谁多排了 100 件？ |
|---|---:|---:|---:|---|
| 方案 A | 300 / 300 | 200 / 300 | 200 / 200 | 产品 B。产品 C 原本已排满 |
| 方案 B | 300 / 300 | 300 / 300 | 100 / 200 | 产品 C。产品 B 原本已排满 |

张三在列表里找到 **「产品 C 缺 100 件」**，再核对策略是「优先级优先」，点选「第 1 轮方案 B」。**方案 B 是候选的排列顺序，产品 B 是产品编码。** 这份方案优先满足了产品 B，留下的是产品 C 的缺口。

文中把这份候选记作 **CB**。只有一份正式计划，意味着无法用两份正式计划做前后对比。具体选哪份试算，取决于经理想追溯的业务问题。

### 第四步，收起列表后核对两份排程

以下按聊天卡片的字段展示，省略右上角的记录时间和刷新按钮。

```text
生成排程报告

目标来源                                      更换 ▾
2027-01 · 正式计划第 1 版（当前）
需求优先、优先级优先、均衡生产 得到相同排程
需求 800 件 · 已排 800 件                     无缺口
开工 2 天 · 日产能 L1 250 件、L2 150 件

☑ 对比试算或正式计划（目标减基准）

基准来源                                      更换 ▾
2027-01 · 候选试算 · 第 1 轮方案 B
优先级优先
需求 800 件 · 已排 700 件                     缺 100 件
产品 C 缺 100 件
开工 2 天 · 日产能 L1 200 件、L2 150 件

分析摘要    [本地规则 ▾]
正式报告 · 生成完成后可在报告中心查看。
[确认生成报告]
```

差异按 **目标减基准** 计算。张三提交前就能预计，已排数量增加 100 件，缺口变化为 −100 件。如果把两边选反，变化的正负号也会反过来。

---

## 三、选择器从哪里拿到当时的产能和缺口？

[聊天卡片初始化](../../web/src/ReportCard.vue#L115)与[独立版本对比页](../../web/src/ComparisonReports.vue#L45)都请求：

```http
GET /api/v1/reports/sources
```

[router.sources()](../../backend/app/reports/router.py#L22) 调用 [display_choices()](../../backend/app/reports/sources.py#L175)。这里分两步读取数据。

**第一步，找回每轮可选的来源。** [choices()](../../backend/app/reports/sources.py#L125) 从当前用户、当前工作区的 `planning_history` 中读取 `generation_ready` 和 `confirm`，按记录时间从新到旧排列。当前任务只保留 CD，历史记录仍能找回 CA、CB 和 CC。

| 历史记录 | 求解轮次 generation | 当时的候选顺序 | 选择器显示 |
|---|---:|---|---|
| r3 · generation_ready | 1 | CA、CB | 第 1 轮方案 A、第 1 轮方案 B |
| r6 · generation_ready | 2 | CC | 第 2 轮方案 A（私有试算） |
| r9 · generation_ready | 3 | CD | 第 3 轮方案 A |
| r11 · confirm | 3 | 确认 CD，生成 P001 | 正式计划第 1 版（当前） |

`revision` 记录任务变更次数，`generation` 记录求解轮次。每轮从方案 A 重新编号。CB 在第一轮的 `candidate_ids` 中排第二，位置 `position = 1`，前端把它显示为 B。看到 r9 时，应查它对应的第 3 轮，不能读成第 9 轮。

**第二步，恢复当时的业务数据。** `display_choices()` 批量读取 `planning_candidate.details` 和对应的 `planning_input.snapshot`。[`freeze()`](../../backend/app/scheduling/inputs.py#L49) 恢复需求、产线、日历和优先级，[`validate()`](../../backend/app/scheduling/validation.py#L36) 根据逐日排产明细核算已排量及各产品缺口。这里没有重新运行排程策略，也没有拿今天的产能覆盖历史输入。

下面是 CB 的来源响应节选。沿用全文的教学短编号，真实请求应原样使用接口返回的键和引用。

```json
{
  "key": "T001:3:CB",
  "ref": {"task_id": "T001", "revision": 3, "candidate_id": "CB"},
  "month": "2027-01",
  "version": null,
  "generation": 1,
  "position": 1,
  "simulation": false,
  "strategies": ["priority_first"],
  "overview": {
    "demand": 800,
    "produced": 700,
    "shortage": 100,
    "gaps": {"C": 100},
    "daily_capacity": {"L1": 200, "L2": 150},
    "working_days": 2
  }
}
```

`simulation = false` 表示 CB 使用当时的正式输入，仍属于未确认的候选。私有试算 CC 使用临时输入，`simulation = true`。如果某条记录的明细缺失或校验失败，`overview` 可能为空，选择器显示「历史排程明细暂不可用」。不能把缺失数据当作零缺口。

---

## 四、选中的卡片如何对应到后端？

[ReportSourcePicker.vue](../../web/src/ReportSourcePicker.vue#L53) 选中一项后返回它的 `key`。张三看到的是业务摘要，程序保留的是精确引用。

| 选择 | 聊天卡片提交的 key | 后端解析出的 ref |
|---|---|---|
| 正式计划第 1 版 | `P001` | `{"plan_id":"P001"}` |
| 第 1 轮方案 B | `T001:3:CB` | `{"task_id":"T001","revision":3,"candidate_id":"CB"}` |

[PlanRef 和 CandidateRef](../../backend/app/reports/models.py#L18) 都可以用作目标或基准。正式计划能通过计划 ID 找到确认记录。候选引用带上任务和修订号，后端才能验证 CB 确实属于 T001 在 r3 时的候选集合。

如果张三只想先看差异，可以在[独立的「版本对比报告」页面](../../web/src/ComparisonReports.vue#L59)选择相同的基准和目标，点击「对比版本」。该页面把两份 `ref` 直接提交给 `POST /api/v1/reports/preview`，返回指标和差异供预览。下面继续走聊天卡片生成文件的流程。

---

## 五、点击「确认生成报告」实际提交什么？

> 源码定位　[ReportCard.vue · submit](../../web/src/ReportCard.vue#L141) → [chat.py · Selection](../../backend/app/reports/chat.py#L25) → [submit](../../backend/app/reports/chat.py#L111)

聊天卡片要求目标已选。勾选对比时，还要选一个不同的基准。张三保留「本地规则」，点击「确认生成报告」。

```http
POST /api/v1/turns/M005/report
```

**浏览器实际提交 PDF**，请求体如下。M005 代表这条消息的 UUID，其他短编号同样用于教学。

```json
{
  "target": "P001",
  "head": 11,
  "main": true,
  "baseline": "T001:3:CB",
  "provider": "demo",
  "format": "pdf"
}
```

`head = 11` 是目标任务提交前的当前修订号，用来防止按过期状态操作。基准键里的 `3` 指向历史候选所在的修订号。两者用途不同。

**后端双格式演示**使用同一接口、同一组来源，首次提交时将 `"format": "pdf"` 改为 `"format": "both"`。后端支持 [xlsx、pdf、both](../../backend/app/reports/export.py#L12)，当前聊天卡片和[工作台新建报告](../../web/src/Planning.vue#L757)固定提交 PDF。后文用 R001 演示双格式分支，同时标出浏览器路径的区别。

这两种请求是二选一的演示。后端把运行编号和提交参数记回原卡片。同一张卡片按原参数重发会返回已有报告状态，换成其他参数重发会提示「这张卡片已经提交，请重新提问」。

首次提交时，`submit()` 重新调用 `choices()` 检查来源归属、目标与基准是否不同，以及目标的 `head` 和 `main` 是否仍然匹配。通过校验后，后端将来源键还原为 `PreviewRequest`。前端不会提交“已排 700 件”这样的指标，报告会从历史明细重新核算。

---

## 六、什么是主线报告，什么是独立报告？

> 源码定位　[reports/chat.py · submit · 第 112 行](../../backend/app/reports/chat.py#L112)　→　[reports/center.py · archive · 第 34 行](../../backend/app/reports/center.py#L34)

**由目标来源决定是否推进排程任务。** 本例的目标 P001 满足主线条件。即使基准 CB 是候选，报告仍走主线。

实际源码：[reports/sources.py · 第 125 行](../../backend/app/reports/sources.py#L125)

```python
"main": bool(
    formal
    and row.current_plan
    and row.stage == "plan_confirmed"
    and row.status == "waiting"
)
```

满足以下条件：

```text
当前来源是正式计划

当前正式计划仍然是生效版本

任务阶段为plan_confirmed

任务状态为waiting
```

则：

```text
main = true
```

进入主线报告流程。

如果用户改用以下任一来源作为**目标**：

```text
第一轮候选CA

或者

第二轮试算CC
```

则：

```text
main = false
```

进入独立报告流程。

它们之间的区别：

| 业务行为 | 主线报告 | 独立报告 |
|---|---|---|
| 创建 report_run | 是 | 是 |
| 创建 report_job | 是 | 是 |
| 生成文件 | 是 | 是 |
| 修改排程任务状态 | 是 | 否 |
| 推进到 report_exported | 是 | 否 |
| 进入正式报告列表 | 是 | 否 |
| 修改正式计划内容 | 否 | 否 |

本例提交前，卡片显示「正式报告 · 生成完成后可在报告中心查看」。若将 CB 设为目标，卡片会提示「独立报告 · 不改变原任务或正式计划，可在助手中查看」。

---

## 七、任务状态从 r11 进入 r12

> 源码定位　[planning/service.py · resume · 第 99 行](../../backend/app/planning/service.py#L99)　→　[planning/machine.py · _launch · 第 316 行](../../backend/app/planning/machine.py#L316)

后端创建 export 命令，继续推进 T001。

进入：

```text
reports/chat.py
    ↓
planning/service.py
    └── resume()
            ↓
planning/machine.py
    └── _launch()
```

核心代码：

```python
elif cmd.action == "export":

    op = Operation(
        kind="export",
        operation_id=uid(),
        generation=s.generation
    )
```

注意：

```python
generation=s.generation
```

这里没有加1。

为什么？

因为报告导出没有发起新一轮排程计算。

所以当前：

```text
generation = 3
```

保持不变。

假设导出操作编号为 R001。

首次主线报告运行编号与导出操作编号使用相同值。

当前 `planning_task`：

```json
{
    "id": "T001",
    "revision": 12,
    "stage": "plan_confirmed",
    "status": "running",
    "state": {
        "generation": 3,
        "plan_id": "P001",
        "report_id": null,
        "pending": {
            "kind": "export",
            "operation_id": "R001",
            "generation": 3
        }
    }
}
```

---

## 八、系统是否又会创建三个 planning_job？

> 源码定位　[planning/store.py · save · 第 178 行](../../backend/app/planning/store.py#L178)

不会。

还记得之前的代码吗？

```python
if op and op.kind != "export":
```

当前：

```text
op.kind = export
```

因此不会创建排程策略作业。

接下来进入报告模块：

[reports/jobs.py · 第 16 行](../../backend/app/reports/jobs.py#L16)

```python
def enqueue(
    store,
    task,
    fmt,
    provider,
    baseline
):
```

---

## 九、为什么生成报告时，还要再创建一份 snapshot？

> 源码定位　[reports/sources.py · build · 第 108 行](../../backend/app/reports/sources.py#L108)　→　[reports/sources.py · read_section · 第 20 行](../../backend/app/reports/sources.py#L20)　→　[reports/metrics.py · calculate · 第 38 行](../../backend/app/reports/metrics.py#L38)　→　[reports/metrics.py · compare · 第 112 行](../../backend/app/reports/metrics.py#L112)

进入：

```text
reports/jobs.py
    ↓
reports/sources.py
    └── build()
            ↓
reports/metrics.py
    ├── calculate()
    └── compare()
```

报告模块分别读取：

```text
目标方案P001
    ↓
候选CD
    ↓
输入I003
    ↓
L1日产能250

基准方案CB
    ↓
任务历史r3
    ↓
输入I001
    ↓
L1日产能200
```

随后根据两份明细计算报告指标。

### 目标指标

```json
{
    "demand": 800,
    "capacity": 800,
    "produced": 800,
    "shortage": 0
}
```

### 基准指标

```json
{
    "demand": 800,
    "capacity": 700,
    "produced": 700,
    "shortage": 100
}
```

### 对比结果

```text
产能增加 = 800 - 700 = 100

排产增加 = 800 - 700 = 100

缺口变化 = 0 - 100 = -100

满足率变化 = 100% - 87.5%
           = 12.5个百分点
```

### 为什么提高 L1 日产能，能补齐 L2 上产品 C 的 100 件缺口？

选择器帮助张三找到了正确的基准。要回答经理的问题，还要核对两份排程的逐日明细。1 月 4 日和 5 日的分配相同，下表列出**每天**的数量。

| 每日排产 | 调整前，第一轮方案 B（CB） | 调整后，正式计划 P001（CD） | 每天变化 |
|---|---:|---:|---:|
| L1 生产 A | 150 件 | 150 件 | 0 |
| L1 生产 B | 50 件 | 100 件 | +50 件 |
| L2 生产 B | 100 件 | 50 件 | −50 件 |
| L2 生产 C | 50 件 | 100 件 | +50 件 |

张三可以这样向经理解释：

> 两天里，产品 B 每天仍然排 150 件。L1 每天多承担 50 件 B，L2 就能少做 50 件 B，把腾出的产能用于 C。这样 C 每天从 50 件提高到 100 件，两个开工日共多排 100 件，正好补齐原来的缺口。

这也解释了为什么必须选对基准。换成第一轮方案 A，L2 当时每天已经能生产 100 件 C。即使总排产同样增加了 100 件，也无法用那组数据说明产品 C 的缺口如何消失。

### 报告保存了哪些事实？

构建完成的报告快照包含目标与基准各自的来源、指标、排产明细，以及按目标减基准计算的差异。

数据库 `report_run`：

| 字段 | 值 |
|---|---|
| id | R001 |
| task_id | T001 |
| task_revision | 12 |
| operation_id | R001 |
| provider | demo |
| snapshot | 目标方案、基准方案及对比指标 |

这份快照有什么作用？

假设生成报告后一周，张三又将 L1 修改到300。

之前已经生成的报告仍然需要显示：

```text
200 → 250
```

不能因为当前业务数据变成300，就把以前的历史报告也改成：

```text
200 → 300
```

因此报告也要有自己的历史事实快照。

---

## 十、为什么一份报告需要多个 report_job？

> 源码定位　[reports/export.py · Format · 第 12 行](../../backend/app/reports/export.py#L12)

实际源码：[reports/jobs.py · add_steps](../../backend/app/reports/jobs.py#L43)

```python
steps = (
    ["analysis", "xlsx", "pdf"]
    if fmt in (None, "both")
    else ["analysis", fmt]
)
```

当前我们模拟：

```text
format = both
```

所以新增三条报告作业。

`report_job`：

| report_id | step | status | attempt | content |
|---|---|---|---:|---|
| R001 | analysis | queued | 0 | NULL |
| R001 | xlsx | queued | 0 | NULL |
| R001 | pdf | queued | 0 | NULL |

如果按照当前实际浏览器按钮提交 PDF，就会只有：

```text
analysis
pdf
```

这两个步骤。

---

## 十一、为什么 analysis 必须先执行？

> 源码定位　[reports/worker.py · execute · 第 111 行](../../backend/app/reports/worker.py#L111)

进入：

[reports/worker.py · 第 34 行](../../backend/app/reports/worker.py#L34)

```python
def claim(owner, tid=None):
```

报告执行线程领取作业时，需要判断前置条件。

报告文件需要使用已经生成的分析摘要。

所以执行顺序为：

```text
            analysis
                │
                ▼
             分析完成
                │
        ┌───────┴───────┐
        ▼               ▼
       xlsx            pdf
```

假设当前 analysis 被 Worker 领取。

| step | status | attempt |
|---|---|---:|
| analysis | running | 1 |
| xlsx | queued | 0 |
| pdf | queued | 0 |

---

## 十二、AI 在报告里面到底做了什么？

实际源码：

[reports/analysis.py · 第 270 行](../../backend/app/reports/analysis.py#L270)

[reports/deepseek.py · 第 26 行](../../backend/app/reports/deepseek.py#L26)

报告首先由程序计算准确的业务指标。

例如：

| 证据 | 业务含义 | 值 |
|---|---|---:|
| M03 | 当前总缺口 | 0 |
| D_capacity | 总产能增加 | +100 |
| D_shortage | 总缺口变化 | −100 |
| C1 | 产品 C 缺口变化 | −100 |

如果使用本地规则：

```text
provider = demo
```

程序直接根据指标和规则组织摘要。

如果选择 DeepSeek，则根据已经计算好的事实、证据以及允许的分析结构生成分析结果。

下面是张三根据[摘要和变化证据](../../backend/app/reports/analysis.py#L165)整理的汇报示例。第九节中关于 B 如何在两条产线之间转移的解释，还需要核对逐日明细。

```text
当前计划已覆盖全部800件生产需求。

与调整前相比，生产能力增加100件。

产品C的交付缺口减少100件。

当前产能利用率仍为100%，没有额外备用产能。
```

这里需要理解：

```text
排程数量由排程算法计算

报告指标由metrics.py计算

分析结论由规则或模型组织

证据由analysis.py进行复核
```

即使模型服务不可用，当前程序也存在降级为本地规则的机制。

---

## 十三、Excel 和 PDF 文件最终保存在哪里？

> 源码定位　[reports/export.py · render · 第 26 行](../../backend/app/reports/export.py#L26)　→　[reports/document.py · assemble · 第 40 行](../../backend/app/reports/document.py#L40)　→　[reports/excel.py · excel · 第 13 行](../../backend/app/reports/excel.py#L13)　→　[reports/pdf.py · pdf · 第 150 行](../../backend/app/reports/pdf.py#L150)　→　[reports/worker.py · settle · 第 81 行](../../backend/app/reports/worker.py#L81)　→　[reports/jobs.py · download · 第 82 行](../../backend/app/reports/jobs.py#L82)

报告分析完成后：

| step | status | analysis | content |
|---|---|---|---|
| analysis | succeeded | 分析结果JSON | NULL |
| xlsx | queued | NULL | NULL |
| pdf | queued | NULL | NULL |

随后两个报告执行线程可以分别领取文件渲染步骤。

代码路径：

```text
reports/worker.py
    └── execute()
            ↓
reports/export.py
    └── render()
            ↓
reports/document.py
    └── assemble()
            │
            ├── reports/excel.py
            │       └── 生成Excel
            │
            └── reports/pdf.py
                    └── 生成PDF
```

渲染成功后：

`report_job`：

| report_id | step | status | content |
|---|---|---|---|
| R001 | analysis | succeeded | NULL |
| R001 | xlsx | succeeded | Excel二进制数据 |
| R001 | pdf | succeeded | PDF二进制数据 |

异步生成的文件内容保存在：

```text
report_job.content
```

该字段使用 PostgreSQL 的 `bytea` 类型。

[聊天卡片](../../web/src/ReportCard.vue#L89)收到运行编号后，只要状态为 `running`，就会在约 1.2 秒后请求 `GET /api/v1/reports/chat/runs/R001`。自动查询遇到错误且上次状态仍在运行时，约 5 秒后再试。

卡片的[目标和基准摘要](../../web/src/ReportCard.vue#L275)取自报告快照。看到「目标已排 800 件，缺口 0 件。较基准减少 100 件缺口。」说明指标已算出。张三还需要看文件步骤是否成功，才能下载相应文件。

| 首次请求的格式 | 成功后可用的下载接口 |
|---|---|
| 聊天卡片 `pdf` | `GET /api/v1/reports/R001/files/pdf` |
| 后端演示 `both` | 上述 PDF 接口和 `GET /api/v1/reports/R001/files/xlsx` |

[下载接口](../../backend/app/reports/router.py#L71)校验资源归属和文件状态后，从对应的作业读取二进制内容。

---

## 十四、报告全部完成后，排程任务如何结束？

> 源码定位　[planning/machine.py · report_ready · 第 369 行](../../backend/app/planning/machine.py#L369)

进入：

[reports/worker.py · 第 166 行](../../backend/app/reports/worker.py#L166)

```python
def merge(...):
```

程序检查报告所有步骤是否已经结束。

确认当前任务修订号、操作编号仍匹配后，执行：

```python
store.machine.report_ready(...)
```

这里沿用全部步骤成功的主线示例。浏览器提交的 PDF 只需摘要与 PDF 成功。双格式请求还要等 Excel 成功。如果一个文件成功、另一个失败，`merge()` 会记录 `REPORT_PARTIAL`，不会按全部成功结束任务。

最终 T001：

```json
{
    "id": "T001",
    "revision": 13,
    "stage": "report_exported",
    "status": "completed",
    "state": {
        "input_id": "I003",
        "generation": 3,
        "selected_candidate_id": "CD",
        "plan_id": "P001",
        "report_id": "R001",
        "pending": null,
        "last_error": null
    }
}
```

张三可以在报告中心查看本次主线报告。报告中的正式目标仍是 P001，基准仍是第一轮方案 B。导出没有把 CB 确认为另一份正式计划。

相关回归用例见 [test_reports.py](../../backend/tests/test_reports.py#L123)。它同时核对旧候选的 L1 日产能和产品 C 缺口、正式目标的排产量，以及两者的差异。

本次业务主线如下。

```text
输入选择
    ↓
排程计算
    ↓
方案对比
    ↓
调整约束
    ↓
私有试算
    ↓
保存重算
    ↓
正式确认
    ↓
生成报告
    ↓
完成
```

---

<a id="scene7"></a>

# 场景07：用户断网、Worker 重启、执行超时、重复点击

前面六个场景都是按照正常执行流程讲解的。

现在我们回到几个不同的历史时刻，分别模拟系统异常。

这些异常是独立分支，不会改变前面正常完成的 r13 示例。

---

## 异常一：用户正在聊天时突然断网

> 源码定位　[chat.py · events · 第 289 行](../../backend/app/chat.py#L289)　→　[chat.py · batch · 第 267 行](../../backend/app/chat.py#L267)　→　[generation.py · 第 24 行](../../backend/app/generation.py#L24)

假设 M001 正在回答。

此时数据库：

`chat_turn`：

| id | status | seq |
|---|---|---:|
| M001 | streaming | 12 |

`turn_event`：

| seq | kind |
|---:|---|
| 9 | tool.result |
| 10 | tool.result |
| 11 | delta |
| 12 | delta |

浏览器已经成功收到：

```text
seq = 12
```

这个时候用户断网了。

### 1. Worker 会停止吗？

不会因为这一次 SSE 连接断开就停止。

Worker 正在执行自己的后台生成流程。

继续产生：

| seq | kind |
|---:|---|
| 13 | delta |
| 14 | delta |
| 15 | delta |
| 16 | turn.done |

数据库最终：

```text
chat_turn.status = completed

chat_turn.seq = 16
```

### 2. 用户重新联网以后怎么办？

浏览器如果仍保留之前的事件位置，就可以从上一次收到的位置继续读取。

例如：

```http
GET /api/v1/turns/M001/events?after=12
```

后端的游标计算：

```python
cursor = max(
    0,
    after,
    last_event_id
)
```

然后查询：

```sql
SELECT *
FROM turn_event
WHERE turn_id='M001'
  AND seq>12
ORDER BY seq
```

返回：

```text
13
14
15
16
```

如果用户直接刷新页面，也可以通过会话历史接口读取已经完成的完整回答。

所以用户断网不会要求大模型重新回答一次。

### 3. 如果断掉的是 Worker 呢？

这又是另一种情况。

假设：

```text
M001.status = streaming
```

但 Worker 进程突然被终止。

此时没有程序继续生成回答。

在 `generation.claim()` 中存在超时处理：

```sql
UPDATE chat_turn
SET status='failed',
    error='生成中断，请重新提问'
WHERE status='streaming'
  AND updated_at < now()-interval '4 minutes'
```

重新运行的 Worker 扫描到符合条件的记录后，会将它标记为失败并写入结束事件。

所以：

| 异常 | 恢复方式 |
|---|---|
| 浏览器断网 | 补读已经保存的事件 |
| 浏览器刷新 | 重新读取历史回答 |
| 模型生成进程中断 | 超时后标记失败，重新提问 |

---

## 异常二：用户点击开始排程以后，HTTP 响应丢失

> 源码定位　[planning/service.py · resume · 第 99 行](../../backend/app/planning/service.py#L99)

假设用户通过排程工作台发起一次生成请求。

```http
POST /api/v1/tasks/T001/resume
Idempotency-Key: KEY100
```

请求：

```json
{
    "conversation_id": "C001",
    "expected_revision": 1,
    "action": "generate",
    "confirmed": true
}
```

后端已经成功执行：

```text
T001 r1 → r2

创建OP001

创建三个planning_job

提交数据库事务
```

但响应返回浏览器的过程中发生断网。

用户没有收到成功结果，于是重新点击。

这时会不会再次生成三个 Job？

---

### 1. planning_command 的作用

实际源码：[planning/service.py · 第 165 行](../../backend/app/planning/service.py#L165)

系统在提交命令时保存：

| user_id | resource | key | task_id |
|---|---|---|---|
| U001 | task/T001 | KEY100 | T001 |

另外还有：

```text
request
response
```

分别保存当时的请求内容和执行结果。

第二次请求使用相同幂等键时：

```python
previous = store.conn.execute(
    text("""
        SELECT request,response
        FROM planning_command
        WHERE user_id=:u
          AND resource=:resource
          AND key=:key
    """),
    params,
).first()
```

如果找到之前记录：

```python
if previous:
    if previous.request != data:
        raise Rejected(
            "幂等键已用于其他命令"
        )

    return dict(previous.response)
```

所以第二次请求直接返回之前的执行结果。

不会重复创建作业。

---

### 2. 如果第二次请求使用不同的幂等键呢？

假设第二次使用：

```text
KEY101
```

那么查不到 KEY100 对应的命令记录。

但是第二次请求仍然携带：

```text
expected_revision = 1
```

此时数据库已经是：

```text
revision = 2
```

程序执行：

```python
if t.revision != body.expected_revision:
    raise Rejected(
        "任务版本已变化，请重新读取"
    )
```

所以旧请求仍会被拒绝。

这里有两层不同的保护。

| 机制 | 解决的问题 |
|---|---|
| Idempotency-Key | 同一个命令重复提交 |
| expected_revision | 使用旧业务状态提交新命令 |

聊天排程卡的 run、trial、apply 还会通过 `chat_turn.schedule` 中的处理记录判断是否重复执行，具体路径与工作台命令存在区别。

---

## 异常三：排程计算过程中，Worker 突然宕机

> 源码定位　[planning/jobs.py · renew · 第 59 行](../../backend/app/planning/jobs.py#L59)　→　[planning/jobs.py · settle · 第 84 行](../../backend/app/planning/jobs.py#L84)　→　[planning/jobs.py · sweep · 第 102 行](../../backend/app/planning/jobs.py#L102)　→　[planning/jobs.py · 第 75 行](../../backend/app/planning/jobs.py#L75)

假设 OP001 三个作业当前状态：

| strategy | status | owner | attempt |
|---|---|---|---:|
| demand_first | succeeded | Worker/0 | 1 |
| priority_first | running | Worker/1 | 1 |
| balanced | succeeded | Worker/2 | 1 |

其中 `priority_first` 对应的记录：

```json
{
    "operation_id": "OP001",
    "strategy": "priority_first",
    "status": "running",
    "attempt": 1,
    "owner": "Worker/1",
    "lease_token": "LEASE002",
    "lease_until": "09:11:00"
}
```

假设：

```text
09:10:00 领取作业

09:10:20 Worker宕机

09:11:00 租约过期
```

这里为什么需要租约？

如果没有租约，数据库一直显示：

```text
status = running
```

其他 Worker 不知道这个作业究竟还在执行，还是原执行者已经消失。

于是它可能永远卡在 running。

---

### 1. 正常执行时，Worker 会续租

进入：

[planning/jobs.py · 第 21 行](../../backend/app/planning/jobs.py#L21)

```python
def renew(...):
```

正常执行期间，系统更新：

```text
heartbeat_at

lease_until
```

相当于告诉系统：

```text
我还在正常处理这条作业。
```

---

### 2. Worker 宕机后，不再续租

租约过期后，存活或重启的协调线程会执行：

```python
sweep()
```

发现这条策略作业已经超过租约有效期。

如果符合重试条件，将其安排为：

```text
status = retry
```

数据库：

| strategy | status | attempt | lease_token |
|---|---|---:|---|
| demand_first | succeeded | 1 | NULL |
| priority_first | retry | 1 | NULL |
| balanced | succeeded | 1 | NULL |

---

### 3. 新的 Worker 再次领取

假设 Worker/3 重新领取成功。

```json
{
    "operation_id": "OP001",
    "strategy": "priority_first",
    "status": "running",
    "attempt": 2,
    "owner": "Worker/3",
    "lease_token": "LEASE004"
}
```

这里需要注意：

```text
task_id 没有改变

operation_id 没有改变

generation 没有改变

attempt 从1变为2

lease_token 已经改变
```

它仍然是原来那条策略作业的第二次执行。

---

### 4. 如果原来的 Worker 突然恢复，会不会覆盖新结果？

假设 Worker/1 当时只是网络卡住。

现在它恢复了，并准备提交结果。

它手里持有：

```text
attempt = 1

lease_token = LEASE002
```

但是当前数据库：

```text
attempt = 2

lease_token = LEASE004
```

`settle()` 更新时会检查：

```sql
AND attempt=:attempt
AND status='running'
AND lease_token=:lease_token
AND lease_until>clock_timestamp()
```

旧 Worker 的更新条件无法命中当前记录。

因此不能覆盖新 Worker 的结果。

---

### 5. 能够无限重试吗？

不能。

当前本地作业存在以下限制：

| 配置 | 当前值 |
|---|---|
| 租约有效期 | 60秒 |
| 最大自动领取次数 | 4次 |
| 第一次重试等待 | 2秒 |
| 第二次重试等待 | 10秒 |
| 第三次重试等待 | 30秒 |
| 单次执行时限检查 | 5分钟 |
| 作业整体时间限制 | 30分钟 |

只有满足可重试条件的失败才会进入相应的自动重试路径。

---

## 异常四：三个策略都计算完了，但归并之前服务重启

> 源码定位　[planning/dispatch.py · merge_ready · 第 76 行](../../backend/app/planning/dispatch.py#L76)　→　[planning/store.py · planning_outbox · 第 283 行](../../backend/app/planning/store.py#L283)

假设：

```text
OP001

需求优先       succeeded
优先级优先     succeeded
均衡生产       succeeded
```

但协调线程还没来得及执行 `merge_ready()`，整个 Worker 进程突然被关闭。

此时：

`planning_task`：

```json
{
    "id": "T001",
    "revision": 2,
    "status": "running",
    "state": {
        "pending": {
            "operation_id": "OP001",
            "generation": 1
        }
    }
}
```

`planning_outbox`：

| task_id | seq | operation_id | consumed_at |
|---|---:|---|---|
| T001 | 2 | OP001 | NULL |

如果待归并操作只存在于程序内存里，进程重启以后就可能不知道还有这个操作需要归并。

现在有了 Outbox：

```text
Worker重新启动
        ↓
运行协调线程
        ↓
执行merge_ready()
        ↓
查询planning_outbox
        ↓
找到尚未消费的OP001
        ↓
检查三个planning_job
        ↓
全部已经成功
        ↓
直接恢复结果归并
        ↓
T001 r2 → r3
```

三个已经成功的策略无需重新计算。

**这就是当前项目中 Outbox 对故障恢复的实际价值。**

---

## 异常五：外部排程引擎已经收到请求，但响应超时

> 源码定位　[planning/remote.py · submit · 第 110 行](../../backend/app/planning/remote.py#L110)　→　[planning/remote.py · probe · 第 202 行](../../backend/app/planning/remote.py#L202)　→　[planning/remote.py · monitor · 第 224 行](../../backend/app/planning/remote.py#L224)

前面主要使用的是本地计算引擎。

假设系统启用了外部排程服务。

调用过程：

```text
ForgePilot Worker
        ↓
发送排程请求
        ↓
外部排程引擎
        ↓
完成排程计算
        ↓
返回结果时网络中断
```

这时候 ForgePilot 没有收到结果。

它能够直接认为外部计算失败了吗？

不能确定。

因为可能有三种情况：

```text
情况一：外部引擎没有收到请求

情况二：外部引擎收到请求，仍在计算

情况三：外部引擎已经成功，响应丢失
```

因此你的项目中引入了：

```text
unknown
```

实际源码：[planning/remote.py · 第 86 行](../../backend/app/planning/remote.py#L86)

外部提交之前，程序会先保存类似记录：

```json
{
    "status": "unknown",
    "remote_state": "submitting",
    "remote_key": "REMOTE001"
}
```

然后使用该 remote_key 调用外部引擎。

如果响应无法确定，就保留待核查状态。

后续：

```text
remote.monitor()
    ↓
remote.probe()
    ↓
使用REMOTE001查询外部计算结果
```

当远端明确返回结果后，再根据真实结果推进本地作业状态。

这里要区分：

| 字段 | 可能的值 |
|---|---|
| planning_task.status | running |
| planning_job.status | unknown |
| planning_job.remote_state | pending、unknown等 |

所以用户看到整体任务还在运行，但具体策略显示需要核查，是合理的。

---

<a id="scene8"></a>

# 场景08：管理员排查为什么用户一直没有获得排程结果

现在假设张三联系管理员：

> 我刚才点击生成生产计划，已经等了很久了，一直没有结果。

管理员拿到这个问题以后，应该如何判断到底是哪一层出了问题？

---

## 一、首先搞清楚用户到底执行到了哪一步

> 源码定位　[monitoring.py · trace · 第 193 行](../../backend/app/monitoring.py#L193)

用户口中的“生成生产计划”，可能对应完全不同的系统状态。

```text
情况一：聊天消息都没有处理完成

情况二：已经生成排程建议卡片，但没有点击开始

情况三：点击开始以后，作业还在排队

情况四：作业正在计算，但某个策略卡住

情况五：所有策略都算完了，结果没有归并

情况六：后台已经计算成功，但用户界面没有更新

情况七：用户已经看到候选，但还没有确认正式计划
```

这些情况在用户眼里都可能表现为：

```text
没有结果
```

所以管理员首先需要找到对应的业务编号。

---

## 二、管理员打开运行监控

> 源码定位　[monitoring.py · observe · 第 41 行](../../backend/app/monitoring.py#L41)　→　[monitoring.py · trace · 第 193 行](../../backend/app/monitoring.py#L193)

用户界面：

```text
系统管理
    ├── 成员与权限
    ├── 操作审计
    └── 运行监控
```

进入运行监控。

后台请求：

```http
GET /api/v1/monitor
```

实际源码：[monitoring.py · 第 184 行](../../backend/app/monitoring.py#L184)

管理员可以查看请求、运行指标、告警及追踪信息。

假设找到：

| trace_id | route | status | elapsed_ms |
|---|---|---:|---:|
| TRACE101 | /conversations/.../turns | 202 | 35 |
| TRACE102 | /turns/.../schedule | 200 | 86 |

看到：

```text
HTTP 200
```

只能证明排程卡片提交请求成功完成。

不能证明后面的三个策略都已经计算成功。

因为排程计算属于异步操作。

---

## 三、检查 Worker 还活着吗？

> 源码定位　[worker.py · heartbeat · 第 19 行](../../backend/app/worker.py#L19)

请求：

```http
GET /api/health/ready
```

实际源码：[main.py · 第 80 行](../../backend/app/main.py#L80)

核心 SQL：

```sql
SELECT EXISTS (
    SELECT 1
    FROM worker_heartbeat
    WHERE name='default'
      AND seen_at > now()-interval '20 seconds'
)
```

假设正常返回：

```json
{
    "status": "ready",
    "revision": "0014",
    "worker": true
}
```

说明当前数据库连接和迁移检查通过，并且最近收到了 Worker 心跳。

如果：

```json
{
    "status": "ready",
    "revision": "0014",
    "worker": false
}
```

则说明在规定时间内没有检测到对应的 Worker 心跳。

此时需要检查 Worker 进程及其数据库连接。

还要注意：

```text
worker=true
```

只能说明 Worker 心跳正常，不能证明每一个策略线程都没有异常。

---

## 四、检查聊天消息有没有生成排程卡片

> 源码定位　[chat.py · history · 第 115 行](../../backend/app/chat.py#L115)　→　[generation.py · claim · 第 20 行](../../backend/app/generation.py#L20)

查询：

```sql
SELECT
    id,
    conversation_id,
    question,
    status,
    schedule,
    error
FROM chat_turn
WHERE id::text='M003';
```

### 情况一

```json
{
    "status": "queued",
    "schedule": null
}
```

说明消息尚未被聊天 Worker 领取。

重点检查：

```text
generation.claim()
```

### 情况二

```json
{
    "status": "completed",
    "schedule": {
        "action": "start",
        "task_id": null,
        "handled": false
    }
}
```

说明聊天已经完成，但排程卡片尚未提交。

此时没有创建 `planning_task`。

### 情况三

```json
{
    "status": "completed",
    "schedule": {
        "task_id": "T001",
        "revision": 2,
        "handled": true
    }
}
```

说明用户已经提交了排程操作。

接下来应该查 T001。

---

## 五、通过 task_id 检查排程任务

> 源码定位　[planning/router.py · read · 第 42 行](../../backend/app/planning/router.py#L42)　→　[planning/store.py · load · 第 62 行](../../backend/app/planning/store.py#L62)

```sql
SELECT
    id,
    revision,
    stage,
    status,
    state
FROM planning_task
WHERE id='T001';
```

假设查询到：

```json
{
    "id": "T001",
    "revision": 2,
    "stage": "input_selection",
    "status": "running",
    "state": {
        "generation": 0,
        "pending": {
            "operation_id": "OP001",
            "generation": 1
        }
    }
}
```

说明当前仍在第一轮计算。

获得：

```text
operation_id = OP001
```

继续根据该操作编号查询作业。

---

## 六、检查三个策略作业

> 源码定位　[planning/router.py · progress · 第 52 行](../../backend/app/planning/router.py#L52)　→　[planning/jobs.py · sweep · 第 102 行](../../backend/app/planning/jobs.py#L102)

```sql
SELECT
    task_id,
    operation_id,
    strategy,
    status,
    attempt,
    owner,
    heartbeat_at,
    lease_until,
    error
FROM planning_job
WHERE operation_id='OP001';
```

假设结果：

| strategy | status | attempt |
|---|---|---:|
| demand_first | succeeded | 1 |
| priority_first | retry | 3 |
| balanced | succeeded | 1 |

那么已经可以判断：

```text
整个排程任务没有完成
        ↓
因为优先级策略尚未进入最终状态
        ↓
这个策略已经被领取三次
        ↓
目前正在等待下一次自动重试
```

接下来应该检查对应策略的错误信息、最后心跳、重试时间、执行引擎。

没有必要让用户重新生成整个排程任务。

---

## 七、如果三个策略都成功了，为什么还没有候选？

> 源码定位　[planning/dispatch.py · work · 第 146 行](../../backend/app/planning/dispatch.py#L146)　→　[planning/dispatch.py · merge_ready · 第 76 行](../../backend/app/planning/dispatch.py#L76)　→　[planning/machine.py · merge · 第 398 行](../../backend/app/planning/machine.py#L398)

继续查询：

```sql
SELECT
    task_id,
    seq,
    kind,
    operation_id,
    consumed_at
FROM planning_outbox
WHERE task_id='T001'
ORDER BY seq;
```

假设结果：

| seq | kind | operation_id | consumed_at |
|---:|---|---|---|
| 1 | start | NULL | NULL |
| 2 | generate | OP001 | NULL |

三个策略已经全部成功。

但是：

```text
OP001.consumed_at = NULL
```

并且任务仍然：

```text
revision = 2

status = running
```

说明这个操作尚未归并完成。

如果这种状态持续存在，接下来应该检查：

```text
planning.dispatch.work()

planning.dispatch.merge_ready()

planning.machine.merge()

planning.store.save()
```

确认协调线程是否运行、操作编号是否匹配、策略集合是否完整、候选结果是否能够通过校验。

---

## 八、如果数据库已经成功，但是用户界面还显示正在计算？

> 源码定位　[planning/router.py · events · 第 127 行](../../backend/app/planning/router.py#L127)

假设数据库：

```json
{
    "id": "T001",
    "revision": 3,
    "stage": "plan_comparison",
    "status": "waiting",
    "state": {
        "candidate_ids": ["CA", "CB"]
    }
}
```

说明后端已经完成排程。

这时候应该检查：

```http
GET /api/v1/tasks/T001
```

是否返回最新任务。

再检查：

```http
GET /api/v1/tasks/T001/events
```

任务事件是否成功送达。

实际源码：[planning/router.py · 第 112 行](../../backend/app/planning/router.py#L112)

任务 SSE 会查询：

```sql
SELECT seq
FROM planning_outbox
WHERE task_id=:t
  AND seq>:pos
ORDER BY seq
LIMIT 100
```

同时发送当前任务及作业的进度快照。

这里与场景01中的聊天 SSE 有什么区别？

| 对比项 | 聊天 SSE | 排程 SSE |
|---|---|---|
| 标识编号 | chat_turn.id | planning_task.id |
| 主要事件来源 | turn_event | planning_outbox |
| 游标 | turn_event.seq | planning_outbox.seq |
| 主要内容 | 聊天文字、工具操作 | 任务版本、作业进度 |
| 结束条件 | 本轮问答结束等 | 当前运行阶段结束等 |

所以以后遇到断流，需要先确定断掉的是哪一条 SSE。

---

## 九、管理员想知道到底是谁把 L1 从200修改到250

> 源码定位　[audit.py · record · 第 44 行](../../backend/app/audit.py#L44)　→　[inputs/drafts.py · 第 154 行](../../backend/app/inputs/drafts.py#L154)

进入：

```text
系统管理 → 操作审计
```

实际源码：[audit.py · 第 162 行](../../backend/app/audit.py#L162)

查询相关业务事件。

整个关联关系：

```text
张三 U001
    ↓
会话 C001
    ↓
聊天消息 M004
    ↓
修改草稿 D001
    ↓
草稿确认操作
    ↓
input_version v2
    ↓
production_capacity L1=250
```

管理员可以结合：

```text
audit_event
input_draft
input_version
chat_turn
```

还原这次生产数据修改。

例如：

| 检查项 | 查询结果 |
|---|---|
| 哪个用户提出修改 | U001 |
| 哪条消息提出修改 | M004 |
| 修改前的值 | 200 |
| 修改后的值 | 250 |
| 使用的基础版本 | v1 |
| 确认后生成的版本 | v2 |
| 对应修改草稿 | D001 |
| 最终状态 | applied |

这里你需要区分两种记录。

```text
runtime_request
    └── 关心一次请求的运行情况
        例如耗时、状态码、接口路径

audit_event
    └── 关心一次业务操作的责任与结果
        例如谁执行了什么操作、是否成功
```

---

## 十、如果整个数据库损坏怎么办？

前面讲到的：

```text
SSE重新连接

Worker重新领取

Outbox重新归并
```

这些恢复机制都有一个前提。

**原始数据库记录仍然存在。**

如果 PostgreSQL 整个数据目录损坏，任务、历史和作业记录都无法读取，就需要使用项目的备份恢复机制。

对应源码：

- [archive.py · 第 150 行](../../backend/app/archive.py#L150)
- [recovery.py · 第 173 行](../../backend/app/recovery.py#L173)
- [consistency.py · 第 89 行](../../backend/app/consistency.py#L89)

整体流程：

```text
产生数据库备份
        ↓
加密封装归档
        ↓
校验归档完整性
        ↓
准备隔离恢复环境
        ↓
导入数据库记录
        ↓
检查业务数据一致性
        ↓
确认各类任务引用和文件可用
```

恢复之后，还需要检查业务记录之间的关联是否正确。

例如：

```text
production_plan P001
    ↓
能否找到候选CD？

候选CD
    ↓
能否找到输入I003？

report_run R001
    ↓
是否仍然具有完整的报告快照？

report_job
    ↓
成功的文件步骤是否仍然具有文件内容？
```

这就是 `consistency.py` 存在的意义。

---

<a id="scene9"></a>

# 最后：把八个场景完整串起来

现在我们重新回到正常完成的这一笔业务。

张三从登录系统开始，到最终生成报告。

在整个过程中，一共发送了五条主要聊天消息。

## 一、聊天消息与排程任务之间的关系

> 源码定位　[chat.py · 第 184 行](../../backend/app/chat.py#L184)　→　[planning/decisions.py · decide · 第 72 行](../../backend/app/planning/decisions.py#L72)　→　[reports/chat.py · submit · 第 112 行](../../backend/app/reports/chat.py#L112)

```text
conversation C001
    │
    ├── M001 查询一月生产数据
    │       └── 调用四个查询工具
    │
    ├── M002 打开生产能力页面
    │       └── page.action ACT001
    │
    ├── M003 生成一月生产计划
    │       └──────────────┐
    │                      │
    ├── M004 修改产能并试算 │
    │       ├── D001       │
    │       └──────────────┤
    │                      ▼
    │              planning_task T001
    │                      │
    │                      ├── 第一轮正式输入计算
    │                      ├── 第二轮私有试算
    │                      ├── 第三轮保存重算
    │                      ├── 选择候选CD
    │                      └── 确认正式计划P001
    │
    └── M005 生成对比报告
            │
            └── report_run R001
                    ├── analysis
                    ├── xlsx
                    └── pdf
```

---

## 二、排程任务完整的13次状态变化

> 源码定位　[planning/machine.py · _save · 第 155 行](../../backend/app/planning/machine.py#L155)　→　[planning/store.py · planning_history · 第 267 行](../../backend/app/planning/store.py#L267)　→　[planning/router.py · history · 第 170 行](../../backend/app/planning/router.py#L170)

| revision | action | stage | status | generation | 发生了什么 |
|---:|---|---|---|---:|---|
| 1 | start | input_selection | waiting | 0 | 创建任务 |
| 2 | generate | input_selection | running | 0 | 提交第一轮计算 |
| 3 | generation_ready | plan_comparison | waiting | 1 | 第一轮完成 |
| 4 | adjust_input | input_selection | waiting | 1 | 切换试算输入 |
| 5 | generate | input_selection | running | 1 | 提交第二轮计算 |
| 6 | generation_ready | plan_comparison | waiting | 2 | 试算完成 |
| 7 | adjust_input | input_selection | waiting | 2 | 切换正式v2输入 |
| 8 | generate | input_selection | running | 2 | 提交第三轮计算 |
| 9 | generation_ready | plan_comparison | waiting | 3 | 第三轮完成 |
| 10 | select | plan_comparison | waiting | 3 | 选择候选CD |
| 11 | confirm | plan_confirmed | waiting | 3 | 确认正式计划 |
| 12 | export | plan_confirmed | running | 3 | 开始报告生成 |
| 13 | report_ready | report_exported | completed | 3 | 整个任务完成 |

以上假设正常执行，没有额外选择、取消、失败重试以及历史分支操作。

---

## 三、最终数据库记录数量

> 源码定位　[planning/store.py · save · 第 178 行](../../backend/app/planning/store.py#L178)　→　[reports/jobs.py · 第 31 行](../../backend/app/reports/jobs.py#L31)

按照这次模拟的正常业务流程，主要新增记录如下。

| 数据库表 | 数量 | 保存的内容 |
|---|---:|---|
| conversation | 1 | 聊天会话C001 |
| chat_turn | 5 | 五条用户问答 |
| turn_event | 多条 | 聊天执行过程 |
| input_draft | 1 | L1从200修改到250 |
| input_version | 2 | 原始v1、新正式v2 |
| planning_input | 3 | 原始输入、试算输入、新正式输入 |
| planning_task | 1 | T001 |
| planning_history | 13 | 13次任务状态保存 |
| planning_outbox | 13 | 对应任务事件 |
| planning_job | 9 | 三轮计算，每轮三个策略 |
| planning_candidate | 4 | CA、CB、CC、CD |
| production_plan | 1 | P001 |
| report_run | 1 | R001 |
| report_job | 3或2 | 双格式请求3条，当前界面PDF请求2条 |
| audit_event | 多条 | 操作审计 |
| runtime_request | 多条 | 请求监控 |

---

## 四、最后一定要分清楚的几个版本和编号

> 源码定位　[planning/models.py · State · 第 56 行](../../backend/app/planning/models.py#L56)　→　[planning/models.py · Task · 第 90 行](../../backend/app/planning/models.py#L90)　→　[planning/models.py · Operation · 第 42 行](../../backend/app/planning/models.py#L42)

这是整个 ForgePilot 最容易混淆的地方。

| 字段 | 当前示例 | 代表什么 |
|---|---|---|
| conversation_id | C001 | 哪一个聊天窗口 |
| chat_turn.id | M004 | 用户发送的哪一句话 |
| input_draft.id | D001 | 哪一份尚待处理或已处理的修改提议 |
| input_version.version | 2 | 当前月份的正式基础数据版本 |
| production_capacity.revision | 2 | L1这条业务记录的修订号 |
| planning_input.id | I003 | 本次计算使用的具体输入快照 |
| planning_task.id | T001 | 哪一份排程任务 |
| planning_task.revision | 13 | 任务累计保存了多少次状态 |
| state.generation | 3 | 当前成功归并到第几轮方案 |
| operation_id | OP003 | 哪一次具体排程操作 |
| planning_job.attempt | 1 | 当前策略作业被领取执行了几次 |
| planning_candidate.id | CD | 哪一份候选生产方案 |
| production_plan.version | 1 | 当前月份正式计划的业务版本 |
| report_run.id | R001 | 哪一次报告生成 |

最终：

```text
基础数据已经修改到第2版

排程任务已经推进到第13次修订

排程方案已经计算了3轮

最终只确认了1版正式生产计划

最终生成了1份对比报告
```

这几个数字能够同时存在，而且完全合理。

**这才是整个 ForgePilot 后端从用户发送消息，到 AI 执行业务、异步计算、人工确认、报告交付以及异常恢复的完整运行过程。**
