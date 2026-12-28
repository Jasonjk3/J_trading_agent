# Linux 服务器 Docker Compose 部署指南

本文档面向把本项目（FastAPI 后端 + Vue3 前端）部署到一台 Linux 服务器，
使用仓库根目录的 `docker-compose.yml` 拉起后端与前端（Nginx）；
MySQL / Redis 直接使用服务器上**已有的实例**，不由本编排启动。

> **只有一个配置文件：仓库根目录的 `.env`**
> 应用启动时读它，docker compose 也把同一份挂载成容器内 `/app/.env`。
> 首次部署用 `bash deploy.sh init` 从 `.env.example` 生成，之后只改这一个文件。

---

## 1. 交付文件清单

| 文件 | 作用 |
| --- | --- |
| `deploy.sh` | **一键部署脚本**：生成配置 / 构建 / 启动 / 等健康检查 / 建管理员 / 备份 |
| `deployment/pack.ps1` | 本地（Windows）一键打包成 tar.gz，供无法访问 GitHub 时上传服务器 |
| `docker-compose.yml` | 编排：backend / frontend（MySQL、Redis 用已有实例） |
| `deployment/backend.Dockerfile` | 后端镜像（Python 3.11 + Uvicorn） |
| `deployment/frontend.Dockerfile` | 前端镜像（Node 构建 → Nginx 托管） |
| `deployment/nginx.conf` | 前端站点配置：SPA 回退、静态缓存、`/v1` 反向代理、SSE 支持 |
| `deployment/entrypoint.sh` | 后端启动脚本：等数据库 → 可选建表 → 启动 uvicorn |
| `deployment/init_db.py` | 幂等建表 + 写入种子数据（模型价格、标签等） |
| `.env.example` | 生产环境变量模板（复制为 `.env`） |
| `.dockerignore` | 排除 `.env`、`node_modules`、`__pycache__` 等，避免密钥进镜像 |

> 旧的 `deployment/Dockerfile`、`deployment/.env` 是**历史遗留**：Dockerfile 引用了
> 不存在的 `pip.conf` / Poetry 配置且端口不一致；`deployment/.env` 是旧项目配置
> （含真实的阿里云 RDS / API Key），本次部署**不读取**，可以直接删掉。
> 若这份代码进过仓库或共享过，请立即轮换其中的密钥。

---

## 1.1 最快路径（3 条命令）

> 前置：服务器上已有 MySQL，并按 §3.1 建好库与账号（默认 `quantitative` / `quant_app`）。
> Redis 只有启用消息管道时才需要。

**情况 A：服务器能访问 GitHub**

```bash
git clone <仓库地址> /opt/agent_trading && cd /opt/agent_trading
bash deploy.sh init     # 生成 .env、填随机密钥，并校验 MYSQL_HOST 是否为容器可访问的地址
vi .env   # 填 LLM / 飞书 / OKX 的 key，确认 MYSQL_* 指向已有数据库
bash deploy.sh          # 构建 + 启动 + 等健康 + 建管理员，一条命令到底
```

**情况 B：服务器连不上 GitHub（就像你推送时的情况）——不用 git，直接传包**

```powershell
# 本地 Windows，一条命令打包（自动排除 .git / node_modules / dist / .env 等）
.\deployment\pack.ps1
# 按屏幕提示执行 scp，例如：
scp "...\agent-trading-20261102-1541.tar.gz" user@服务器IP:/opt/
```

```bash
# 服务器上，两条命令
mkdir -p /opt/agent_trading && tar -xzf /opt/agent-trading-*.tar.gz -C /opt/agent_trading
cd /opt/agent_trading && bash deploy.sh init && vi .env && bash deploy.sh
```

`deploy.sh` 支持：`init | up(默认) | update | admin | dbcheck | ps | logs | backup | down | config`，
没有参数时等价于 `up`（完整构建+启动）。数据库在容器外，`dbcheck` 用来验证容器能否连上它。

**提速提示**：国内服务器先在 `.env` 里把 `PIP_INDEX_URL` 改成
`https://mirrors.aliyun.com/pypi/simple/`、`NPM_REGISTRY` 改成 `https://registry.npmmirror.com`，
后端镜像构建时间通常能从 10 分钟级降到 2-4 分钟。

---

## 2. 部署架构

```
                 Internet
                    │  :80（建议再套一层 HTTPS）
        ┌───────────▼────────────┐
        │ frontend (nginx:80)    │  静态站点 + /v1 反向代理
        └───────────┬────────────┘
                    │ http://backend:5005
        ┌───────────▼────────────┐
        │ backend  (uvicorn)     │  单进程：API + 后台任务
        └───────┬────────────────┘
                │ 连接已有实例（不在本编排内）
     ┌──────────▼─────────┐   ┌────────────────────┐
     │ MySQL（已有）       │   │ Redis（已有，可选） │
     └────────────────────┘   └────────────────────┘
```

要点：

- 前端与后端**同源**：浏览器只访问 `http://服务器IP/`，所有接口走 `/v1/**` 由 Nginx 转发，
  因此不存在跨域问题（后端 CORS 当前是 `allow_origins=["*"]`，与 `credentials=true` 组合
  在浏览器里其实是不合法的，同源部署可以完全绕开这个坑）。
- 后端必须是**单进程**（`WEB_CONCURRENCY=1`）：消息面采集、数据监控、交易调度等
  后台任务都在进程内启动，多 worker 会重复执行、重复下单。
- MySQL / Redis 是**宿主机或云上已有实例**：容器里不能用 `127.0.0.1` 连宿主机，
  同机请用 `host.docker.internal`（compose 里已配 `extra_hosts: host-gateway`），
  RDS 或其他机器用内网地址。数据库的备份/恢复用 `bash deploy.sh backup`。

---

## 3. 服务器前置要求

| 项目 | 要求 |
| --- | --- |
| 系统 | 任意主流发行版（Ubuntu 20.04+ / Debian 11+ / CentOS Stream 8+） |
| Docker | 24+，含 Compose v2（`docker compose version` 可用） |
| 配置 | 2 核 4G 起步；`requirements.txt` 含 xgboost / prophet / matplotlib / scikit-learn，镜像构建内存峰值约 1.5G |
| 磁盘 | 建议 ≥ 20G（后端镜像约 1.5–2.5G） |
| 网络 | 能访问 PyPI / npm（或使用镜像源），运行期需要访问大模型 API 与 OKX |

安装 Docker（以官方脚本为例，国内可用镜像站）：

```bash
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker
docker compose version
```

防火墙只放行需要的端口（示例，按实际调整）：

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

### 3.1 准备 MySQL / Redis（使用已有实例）

本编排不再启动数据库容器，所以部署前要确认已有实例能被**容器**访问到。

**建库建账号**（在已有 MySQL 上执行一次；库名/账号与 `.env` 保持一致）：

```sql
CREATE DATABASE IF NOT EXISTS quantitative
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- 容器 IP 不固定，用 % 最省事；要求更严可限制到 docker 网段
CREATE USER IF NOT EXISTS 'quant_app'@'%' IDENTIFIED BY '换成强密码';
GRANT ALL PRIVILEGES ON quantitative.* TO 'quant_app'@'%';
FLUSH PRIVILEGES;
```

**确认访问方式**：

| MySQL 位置 | `MYSQL_HOST` 填什么 | 还要做什么 |
| --- | --- | --- |
| 同一台 ECS（自建/宝塔） | `host.docker.internal` | `my.cnf` 里 `bind-address = 0.0.0.0`（不能是 127.0.0.1）；账号用 `'user'@'%'` |
| 阿里云 RDS（同 VPC） | 实例内网地址 `rm-xxxx.mysql.rds.aliyuncs.com` | RDS 白名单里加上 ECS 的**私网 IP** |
| 另一台服务器 | 那台机器的私网 IP | 安全组放行 3306（只对 ECS 私网 IP） |

**Redis**：只有 `ENABLE_PIPELINE=true` 的消息管道会用；地址填 `host.docker.internal`（同机）或内网地址，有密码就填 `REDIS_PASSWORD`。其余功能不需要 Redis。

部署后可随时验证连通性：

```bash
bash deploy.sh dbcheck      # 从 backend 容器里直连测试，并打印库内表数量
```

---

## 4. 上传代码

方式一（推荐，服务器有 Git 权限）：

```bash
cd /opt
sudo mkdir -p agent_trading && sudo chown "$USER":"$USER" agent_trading
git clone <你的仓库地址> agent_trading
cd agent_trading
```

方式二（本地打包上传）：

```bash
# 本地 PowerShell
scp -r D:\project\agent_trading user@服务器IP:/opt/agent_trading
```

> 上传时不要带 `agent_web/node_modules`、`.venv`、`__pycache__`（`.dockerignore` 已做排除，
> 但仍会影响上传速度）。

---

## 5. 准备环境配置文件

```bash
cd /opt/agent_trading
cp .env.example .env
chmod 600 .env
vi .env
```

必须修改的项：

| 变量 | 说明 |
| --- | --- |
| `SECRET_KEY` | JWT 签名 + 交易所密钥加密都用它。**生成一次就固定下来**，后期修改会导致所有 Token 失效、已加密的交易所 API Key 无法解密 |
| `MYSQL_HOST` / `MYSQL_PORT` | 已有 MySQL 的地址。**同机自建填 `host.docker.internal`**；RDS 填内网地址；其他机器填私网 IP。不要填 `127.0.0.1`（那指向容器自身） |
| `MYSQL_USERNAME` / `MYSQL_PASSWORD` / `MYSQL_DB` | 应用连接已有 MySQL 的账号与库名，需提前建好（见 §3.1） |
| `REDIS_HOST` / `REDIS_PORT` | 已有 Redis 地址，仅 `ENABLE_PIPELINE=true` 时用到 |
| 模型配置（不在 `.env`） | **模型与密钥统一在「模型管理」里配置**：先加 API 配置，再加模型，然后把某个模型设为默认（`POST /v1/model-management/models/{id}/set-default`）。未显式绑定模型的 Agent 使用默认模型；没有默认模型时这些 Agent 会被跳过，接口照常启动 |
| `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` | 可选，仅供个别调试脚本；Agent 运行时不读取（改成从数据库读模型） |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 启动流程会注册飞书助手 Agent，注册失败会直接抛出异常中断启动 |
| `OKX_*` | 行情与交易功能需要；不配置则相关接口报错 |
| `ENABLE_LIVE_TRADING_SCHEDULER` | 首次部署务必保持 `false` |
| `TRADING_SANDBOX_MODE` | 首次部署保持 `true` |
| `WEB_PORT` | 若服务器 80 端口已被占用，改成 `8080` 等 |
| `PIP_INDEX_URL` / `NPM_REGISTRY` | 国内服务器建议改成阿里云 PyPI 与 npmmirror，否则构建可能很慢或失败 |

生成随机密钥的两种方式：

```bash
openssl rand -base64 48
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

关键注意事项：

1. **`MYSQL_HOST` 必须指向已有 MySQL**（同机 `host.docker.internal`，RDS 用内网地址）。
   应用用 `python-dotenv` 以 `override=True` 加载容器内 `/app/.env`，该文件会覆盖 compose
   `environment` 里设置的同名变量，所以数据库地址只能在这份文件里改，写在 compose 里无效。
2. 该文件同时被 compose 用于 `${...}` 变量替换，因此 `WEB_PORT`、`BACKEND_PORT`、
   `PIP_INDEX_URL`、`NPM_REGISTRY`、`VITE_API_BASE_URL` 也写在这里。
3. 文件里**不要写行内注释**（`KEY=value  # 说明`），compose 的 env_file 解析器会把注释当成值的一部分。
4. `MYSQL_PASSWORD` 会被直接拼进 SQLAlchemy 连接串（`mysql+aiomysql://user:pass@host`），
   请避开 `@ : / ? # %` 等字符，否则需要 URL 编码。

可选：先做一次语法与变量校验（不会启动容器）：

```bash
docker compose --env-file .env config >/dev/null && echo OK
```

---

## 6. 构建并启动

```bash
cd /opt/agent_trading
docker compose --env-file .env up -d --build
```

由于每次都要带 `--env-file`，建议加个别名：

```bash
echo "alias dc='docker compose --env-file .env'" >> ~/.bashrc
source ~/.bashrc
# 之后可直接：dc up -d --build / dc ps / dc logs -f backend
```

首次启动流程：

1. 校验 `.env`（`bash deploy.sh` 会先做，地址写错会提前提示）；
2. 构建后端镜像（安装 Python 依赖，5–15 分钟，视网速而定）；
3. 构建前端镜像（`npm ci` + `vite build`）；
4. 后端 `/app/deployment/entrypoint.sh` 等待已有 MySQL 的端口可连通 → 执行 `init_db.py` 补建缺失的表；
5. 启动 uvicorn（0.0.0.0:5005）；
6. 前端 Nginx 启动，监听宿主机 `${WEB_PORT}`。

查看进度：

```bash
dc ps
dc logs -f backend
```

> 如果前端构建阶段因历史代码的类型错误失败，Dockerfile 已内置回退：
> `npm run build || npx vite build`（跳过 `vue-tsc` 类型检查，仅做打包）。

---

## 7. 初始化管理员账号

应用不会自动创建管理员，需要在后端容器里执行一次脚本（脚本是幂等的，已存在会提示）：

```bash
cd /opt/agent_trading
docker compose --env-file .env exec backend \
  python scripts/init_admin_user.py
```

脚本读取 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 环境变量，未设置时交互式输入，默认 `admin / admin123`。
非交互式创建示例：

```bash
docker compose --env-file .env exec \
  -e ADMIN_USERNAME=admin -e ADMIN_PASSWORD='一个强密码' \
  backend python scripts/init_admin_user.py
```

也可以给 `entrypoint.sh` 传任意命令（entrypoint 会原样 `exec`）：

```bash
docker compose --env-file .env run --rm backend python deployment/init_db.py
```

---

## 8. 验证

```bash
# 1) 容器状态：backend 应为 healthy
dc ps

# 2) 后端直连（仅在服务器本机可用，端口绑定 127.0.0.1）
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5005/openapi.json   # 期望 200

# 3) 前端站点
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/                    # 期望 200
curl -s http://127.0.0.1/healthz                                              # 期望 ok

# 4) 经 Nginx 访问后端接口（未登录应返回业务错误而非 502）
curl -s http://127.0.0.1/v1/auth/me

# 5) 浏览器验证
#    打开 http://服务器IP/ → 登录页 → 用第 7 步的账号登录
#    → 智能助手页面发一条消息，确认流式输出正常（验证 SSE 未被缓冲）
```

检查清单：

- [ ] `dc ps` 两个容器均为 `running`，`backend` 为 `healthy`
- [ ] `bash deploy.sh dbcheck` 能从容器内连上已有 MySQL 并列出表
- [ ] `dc logs backend | grep 服务初始化完成`
- [ ] 页面能打开、能登录、列表页有数据（说明 `/v1` 反代正常）
- [ ] 智能助手可以流式输出（说明 Nginx SSE 配置生效）
- [ ] 服务器时间正确：`docker compose exec backend date` 显示东八区

---

## 9. 只部署后端（不用 Docker / 或只跑 API）

### 9.1 直接用 Docker 只跑后端

```bash
docker build -f deployment/backend.Dockerfile -t agent-trading-backend .
docker run -d --name agent-backend --restart unless-stopped \
  --env-file .env \
  -v "$PWD/.env:/app/.env:ro" \
  -p 127.0.0.1:5005:5005 \
  agent-trading-backend
```

### 9.2 裸机 Python 方式（本机 systemd 守护）

```bash
cd /opt/agent_trading
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# 首次建表
python deployment/init_db.py
# 创建管理员
ADMIN_USERNAME=admin ADMIN_PASSWORD='强密码' python scripts/init_admin_user.py

# 前台试跑
python -m uvicorn app:create_app --factory --host 0.0.0.0 --port 5005 --workers 1
```

`main.py` 里端口是写死的 `5005`，用 uvicorn 命令则可以自行指定。
生产建议用 systemd 托管：

```ini
# /etc/systemd/system/agent-backend.service
[Unit]
Description=agent_trading backend
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/agent_trading
EnvironmentFile=/opt/agent_trading/.env
ExecStart=/opt/agent_trading/.venv/bin/python -m uvicorn app:create_app --factory \
    --host 0.0.0.0 --port 5005 --workers 1 --proxy-headers --forwarded-allow-ips='*'
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agent-backend
sudo journalctl -u agent-backend -f
```

> 注意：`ENVIRONMENT=pro` 时日志是 JSON 到 stderr，systemd/journald 会原样收集。

---

## 10. 只部署前端（静态站点）

前端是纯静态产物，服务器**不需要 Node**，可以在任意机器构建后上传，也可以让 Docker 构建。

### 10.1 用 Docker（推荐，和全栈部署一致）

```bash
docker build -f deployment/frontend.Dockerfile -t agent-trading-frontend .
docker run -d --name agent-frontend --restart unless-stopped \
  -p 80:80 agent-trading-frontend
```

### 10.2 本地构建后上传 dist

```bash
cd agent_web
npm ci
# 同源部署（Nginx 反代 /v1）：留空
VITE_API_BASE_URL= npm run build
# 前后端分离部署：填后端地址
# VITE_API_BASE_URL=https://api.example.com npm run build

scp -r dist/* user@服务器IP:/var/www/agent_trading/
```

服务器上的 Nginx 站点配置可直接照抄 `deployment/nginx.conf`，
把 `set $backend "http://backend:5005";` 改成实际后端地址，例如
`set $backend "http://127.0.0.1:5005";`，并删除 `resolver 127.0.0.11` 这一行
（那是 Docker 内置 DNS）。如果后端在其他服务器，改成
`set $backend "https://api.example.com";`。

**分离部署的额外要求**：

1. 浏览器会跨域访问后端，需确认后端 CORS 策略。当前代码是
   `allow_origins=["*"] + allow_credentials=True`，不符合 CORS 规范，
   部分浏览器会拦截。稳妥做法是把前端与后端放在同一域名下（推荐），
   或修改 `app/public/factory.py` 中的 CORS 配置，显式列出前端域名并去掉
   `allow_credentials`（本项目用 `Authorization: Bearer`，不依赖 Cookie）。
2. 后端也要能对外访问（不能只绑 `127.0.0.1`），并建议上 HTTPS，
   否则浏览器对混合内容（HTTPS 页面调 HTTP 接口）会直接拦截。

---

## 11. 日常运维

```bash
cd /opt/agent_trading

# 状态 / 资源占用
dc ps
docker stats --no-stream

# 日志（后端日志走 stderr，被 docker 收集并轮转：50MB × 5）
dc logs -f --tail=200 backend
dc logs -f --tail=100 frontend

# 重启单个服务（改完 .env 后必须重建/重启才生效）
dc restart backend
dc up -d --force-recreate backend

# 发版更新
git pull
dc up -d --build            # 只改了某个服务的代码时也可：dc up -d --build backend
dc image prune -f           # 清理旧镜像

# 进容器排查
dc exec backend bash
dc exec backend python -c "import app, sys; print('import ok')"
bash deploy.sh dbcheck      # 测试容器到已有 MySQL 的连通性
```

数据库备份与恢复（建议加进 crontab 每日执行）。数据库在容器外，`deploy.sh backup`
会自动选宿主机 `mysqldump`，没有则用一次性 `mysql:8.0` 容器：

```bash
# 备份（输出 ./backups/mysql-YYYYmmdd-HHMMSS.sql.gz）
bash deploy.sh backup

# 恢复（在 MySQL 所在机器上执行；远程则把 -h 改成对应地址）
gunzip -c backups/mysql-20261103-120000.sql.gz | mysql -h127.0.0.1 -uquant_app -p quantitative
```

停止服务（**外部 MySQL 的数据不受影响**，本编排没有数据卷）：

```bash
dc down            # 停止并删除前后端容器
dc image prune -f  # 清理旧镜像
```

---

## 12. 常见问题排查

| 现象 | 排查与处理 |
| --- | --- |
| `Unknown MySQL server host 'mysql'` / 后端连库超时 | `MYSQL_HOST` 还留着旧的 compose 服务名 `mysql`。本编排没有 MySQL 容器：同机改成 `host.docker.internal`，RDS/其他机器填内网地址。先跑 `bash deploy.sh dbcheck` 定位 |
| `Can't connect to MySQL server on 'host.docker.internal'` | ① MySQL 只监听了 `127.0.0.1` → `my.cnf` 改 `bind-address = 0.0.0.0` 后重启；② 账号是 `'user'@'localhost'` → 需要 `'user'@'%'`（容器 IP 不固定）；③ 云 RDS 白名单没加 ECS 私网 IP；④ 安全组没放行 3306 |
| `Access denied for user 'quant_app'@'172.x.x.x'` | 账号主机部分不匹配或密码不同：重新执行 §3.1 的 `CREATE USER ... 'quant_app'@'%'` 与 `GRANT`，密码要和 `.env` 一致 |
| 后端容器反复重启（`Restarting`） | `dc logs --tail=200 backend`。最常见原因：`SECRET_KEY` 未设置、飞书 App 凭据缺失、数据库连接失败 |
| 日志出现「跳过协调Agent / 跳过智能助手Agent：模型管理中没有默认模型」 | 正常现象：模型统一来自数据库，**没有默认模型时这些 Agent 不注册，接口照常可用**。登录前端 →「模型管理」→ 把某个模型「设为默认」→ `dc restart backend`。也可直接调接口：`POST /v1/model-management/models/{id}/set-default` |
| 启动日志提示 `is_default` 兼容检查失败 | 数据库账号缺少 ALTER 权限；用 root 手动执行一次 `scripts/sql/add_model_is_default.sql` |
| 决策/回测报「决策 LLM 未配置」 | 策略里没有 `decisionLlmModelId`，交易 Agent 也没绑定 `llm_model_id`；到「模型管理」选一个模型设为默认不行——决策链路必须显式指定模型 |
| 页面 502 / `host not found in upstream` | backend 未启动或崩溃；`dc ps`、`dc logs backend`。nginx 用变量 + 内置 DNS 解析，不会因后端重建而卡死，但后端彻底挂掉时返回 502 |
| 页面能开但接口 404 | 确认访问的是 `/v1/...`；确认前端构建时 `VITE_API_BASE_URL` 为空（同源），否则会绕过 Nginx 直连后端地址 |
| 智能助手回复不流式、一次性出现 | Nginx 缓冲未关闭。`deployment/nginx.conf` 中 `/v1/` 已设 `proxy_buffering off`，若自行改过配置请确认；同时确认前置 CDN/负载均衡也未开缓冲 |
| 时间不对（差 8 小时） | 容器已设 `TZ=Asia/Shanghai`；若宿主机时间错误，先 `timedatectl set-timezone Asia/Shanghai`；若数据库在别的机器，时区也要对齐 +08:00 |
| 构建卡在 `pip install` / `npm ci` | 网络问题。改 `.env` 里的 `PIP_INDEX_URL`、`NPM_REGISTRY` 为国内镜像后重新 `up -d --build` |
| 构建时 OOM（`Killed`） | 依赖较重，加 swap 或换更大内存机器：`fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile` |
| 前端构建报类型错误 | Dockerfile 已回退到 `npx vite build`；也可在本地先 `npm run build` 修好类型再部署 |
| 管理员登录 401/登录后立刻退出 | 确认 `SECRET_KEY` 在多次发版间没有变化；确认浏览器时间正常 |
| 需要 Swagger 调试 | 默认不对外暴露。`dc exec backend curl -s localhost:5005/docs` 或在 `nginx.conf` 里解开注释的 `/docs`、`/openapi.json` 段落 |
| 某些 Agent 工具报 `npx: not found` | 飞书 MCP 文档检索工具依赖 Node 的 `npx`，默认未装（按需才用）。如确需使用，在 `deployment/backend.Dockerfile` 中追加 `nodejs npm` 安装 |

---

## 13. 上线前的安全与风控建议

1. **密钥**：`.env` 权限 `600`；`deployment/.env` 里的历史密钥（阿里云 RDS、
   OpenAI/DeepSeek、Redis 口令）应视为已泄露并轮换。
2. **HTTPS**：在宿主机用 Nginx/Caddy/Cloudflare 终止 TLS 后转发到 80 端口，或直接在前面挂
   反向代理；交易类系统强烈建议全程 HTTPS。
3. **端口暴露**：只暴露 80/443。后端 5005 只绑 `127.0.0.1`，MySQL 3306 不映射到公网。
4. **交易开关**：`ENABLE_LIVE_TRADING_SCHEDULER=false`、`TRADING_SANDBOX_MODE=true` 起步，
   先用模拟盘/回测验证策略，再逐个打开；打开实盘前确认 OKX 账户、权限与风控配置。
5. **CORS**：当前是全放开，同源部署时影响有限；一旦前后端分域名，请先收紧
   `app/public/factory.py` 的 CORS 白名单。
6. **备份**：数据库与 `.env` 一起备份；`SECRET_KEY` 丢失等于交易所密钥需要重新录入。
7. **监控**：`docker compose` 的健康检查只是基础存活探测，建议再接入日志/告警（如飞书机器人）。
