# ForgePilot · 本机部署与发布验收

本包供内部评审和演练。数据库采用独立 PostgreSQL 16，当前迁移版本 0014。使用 Python 3.12、uv、Node.js 24。所有命令从解压后的根目录执行。

## Windows 本机启动

在没有其他 ForgePilot 实例占用端口的环境执行以下命令，每条成功后继续。首次运行 init_env.py 会生成随机数据库密码，请保管好生成的 .env。

```powershell
python scripts/init_env.py
python scripts/install_pg.py
.\scripts\postgres.ps1 start
Set-Location web
npm.cmd ci
Set-Location ..
python scripts/dev.py
```

打开 http://127.0.0.1:15173 ，在另一终端执行 `python scripts/smoke.py 15173`。停止应用用 `python scripts/dev.py --stop`，停止数据库用 `.\scripts\postgres.ps1 stop`。

## Docker Compose 演示

先安装 Docker Compose 和 Python。空目录解包后只需初始化一次环境文件。已有 .env 时跳过第一条。容器使用自己的命名卷，和本机数据库相互独立。

```powershell
python scripts/init_env.py
docker compose config --quiet
docker compose up -d --build
python scripts/smoke.py
docker compose ps
```

打开 http://127.0.0.1:18080 。先检查 Worker、迁移版本和三个示范角色，再登录。服务停止用 `docker compose down`，保留卷。禁止在已有数据的环境加 -v。默认 demo 仅供本机学习，正式环境需单独配置权限、网络、密钥及备份策略。

## 检查候选包

在开发项目根目录执行 `python scripts/release.py build`。输出位于 `.local/releases` 下的新目录。使用 `python scripts/release.py verify 文件路径` 核对 ZIP 及其内部清单，SHA256.txt 放在 ZIP 旁边。跨机器交付时请从可信渠道另行核对摘要。清单不能证明发布者身份。

源码包含依赖锁文件，安装依赖需要可用的软件源。DEPENDENCIES.json 仅列出锁定版本及可读取的许可元数据。项目授权、第三方声明和公开发布需要负责人另行确认。
