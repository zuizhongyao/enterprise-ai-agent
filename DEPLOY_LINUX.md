# Linux 虚拟机部署手册

本文档说明如何把 **Enterprise AI Agent** 部署到一台 Linux 虚拟机（Ubuntu / Debian / CentOS）。

**默认安装目录：`/opt/enterprise-ai-agent`**。所有代码、配置、日志、数据都在这个目录下。

---

## 一、部署前准备

| 项目 | 要求 |
| --- | --- |
| 系统 | Ubuntu 20.04+ / Debian 11+ / CentOS 7+ |
| 内存 | ≥ 4GB（n8n + PostgreSQL + 后端同时运行） |
| 磁盘 | ≥ 20GB |
| 网络 | 能访问 Docker Hub 与 apt/yum 源 |
| 端口 | 18000 / 15173 / 15432 / 16379 / 15678 未被占用（已避开旧项目默认端口） |
| 权限 | 当前用户可用 `sudo`（`/opt` 通常属 root） |

> 脚本会**自动安装 Docker 和 Docker Compose**，虚拟机上无需预先安装。

---

## 二、上传项目到虚拟机（只需一次）

把项目从开发机传到虚拟机的家目录即可，**不需要手动建 `/opt` 目录**：

```bash
# 方式 A：scp 直接传输（把 IP 换成虚拟机地址）
scp -r D:/vb_app/enterprise-ai-agent user@192.168.1.100:~/

# 方式 B：先打包再传
tar -czf enterprise-ai-agent.tar.gz enterprise-ai-agent
scp enterprise-ai-agent.tar.gz user@192.168.1.100:~/
# 在虚拟机上解压
tar -xzf enterprise-ai-agent.tar.gz
```

也可以先把项目推到 GitHub，在虚拟机上 `git clone` 到家目录。

---

## 三、一键部署

登录虚拟机，在**项目源码目录**（比如 `~/enterprise-ai-agent`）执行一条命令：

```bash
cd ~/enterprise-ai-agent
bash deploy.sh
```

`deploy.sh` 会自动完成：

1. 创建 `/opt/enterprise-ai-agent`（需要时自动 `sudo`），把项目代码同步过去
2. 修正安装目录属主，保证当前用户可写
3. 检查并安装 Docker / Docker Compose
4. 首次部署从 `.env.example` 生成 `.env`（默认 mock 模型，零成本启动）
5. 创建 `logs/` 和 `data/`
6. **命名与端口冲突预检**（只拦其他项目的同名容器，本项目重复部署不会误报）
7. 构建后端镜像并启动全部 5 个服务
8. 等待 PostgreSQL 和后端健康检查通过
9. 初始化模拟业务数据（幂等）

看到 `Enterprise AI Agent 已部署！` 即成功。之后所有操作都在 `/opt/enterprise-ai-agent` 下进行。

### 几种部署方式

```bash
# 默认：装到 /opt/enterprise-ai-agent
bash deploy.sh

# 指定安装目录（第一个参数）
bash deploy.sh /data/ai-agent

# 用环境变量指定
EAI_INSTALL_DIR=/data/ai-agent bash deploy.sh

# 源码已经在 /opt/enterprise-ai-agent 里，就原地部署
cd /opt/enterprise-ai-agent && bash deploy.sh
```

> **可重复执行**：改完代码再跑一次 `bash deploy.sh` 即可更新部署。脚本不会覆盖已有的 `.env`、`data/`、`logs/`、`backups/`；同名容器如果是本项目自己创建的，会被原地更新而不是报错。

> **注意**：如果脚本提示"当前用户无权访问 Docker"并把你加入了 docker 组，需要 `exit` 重新登录 SSH 后再执行一次 `bash deploy.sh`（本次部署会自动用 sudo 完成）。

### 安装目录里有什么

```
/opt/enterprise-ai-agent/
├── docker-compose.yml    # 5 服务编排
├── deploy.sh             # 一键部署（幂等）
├── ops.sh                # 运维入口
├── .env                  # 首次部署自动生成，权限 600
├── backend/ frontend/ scripts/ workflows/ tests/ docs/
├── data/                 # 本地 SQLite 数据（PostgreSQL 模式下不用）
├── logs/                 # 应用日志（挂载进容器）
└── backups/              # ops.sh backup 生成的数据库备份
```

PostgreSQL 与 n8n 的数据存在 Docker 命名卷 `eaiagent_pgdata` / `eaiagent_n8ndata`，不随源码删除而丢失。

---

## 四、容器命名规范（重要）

所有容器、网络、数据卷都带统一前缀，**不会与虚拟机上已有容器重名**。默认前缀为 `eaiagent`：

| 资源类型 | 名称 | 说明 |
| --- | --- | --- |
| 后端容器 | `eaiagent-backend` | FastAPI 服务 |
| 前端容器 | `eaiagent-frontend` | React Dashboard |
| 数据库容器 | `eaiagent-postgres` | PostgreSQL |
| 缓存容器 | `eaiagent-redis` | Redis |
| 自动化容器 | `eaiagent-n8n` | n8n |
| Docker 网络 | `eaiagent_eai-net` | 内部隔离网络 |
| 数据卷 | `eaiagent_pgdata` / `eaiagent_n8ndata` | 数据库/n8n 持久化 |

### 如何修改前缀（避免冲突）

如果虚拟机上已经有别的容器叫 `eaiagent-backend`，部署脚本会在**启动前中止**并提示改名：

```bash
sudo nano /opt/enterprise-ai-agent/.env
# 把 EAI_PREFIX=eaiagent 改成独一无二的值，例如：
EAI_PREFIX=eai_prod
```

改完重新 `bash deploy.sh` 即可。前缀可用字母、数字、下划线、连字符，建议 5-15 字符、项目专属。

### 端口冲突

宿主机端口全部可配置（容器内端口不变）：

| 变量 | 默认端口 | 服务 |
| --- | --- | --- |
| `BACKEND_PORT` | 18000 | 后端 API |
| `FRONTEND_PORT` | 15173 | 前端 |
| `POSTGRES_PORT` | 15432 | 数据库 |
| `REDIS_PORT` | 16379 | Redis |
| `N8N_PORT` | 15678 | n8n |

> 首次部署前先想好前缀和端口，之后不要随意改前缀——改前缀会被 Compose 视为新项目，旧容器会成为"孤儿"需要手动清理（见 Q7）。

---

## 五、访问服务

部署成功后脚本会打印虚拟机 IP。端口以 `.env` 为准，下表为默认值：

| 服务 | 地址 | 端口变量 | 说明 |
| --- | --- | --- | --- |
| API 文档 | http://\<虚拟机IP\>:18000/docs | `BACKEND_PORT` | Swagger 交互文档 |
| 健康检查 | http://\<虚拟机IP\>:18000/api/health | `BACKEND_PORT` | 返回数据库/LLM 状态 |
| 工具列表 | http://\<虚拟机IP\>:18000/api/tools | `BACKEND_PORT` | 已注册的 Agent 工具 |
| 前端 Dashboard | http://\<虚拟机IP\>:15173 | `FRONTEND_PORT` | React 管理后台 |
| n8n 自动化 | http://\<虚拟机IP\>:15678 | `N8N_PORT` | 内网免登录（已关闭用户管理） |
| PostgreSQL | \<虚拟机IP\>:15432 | `POSTGRES_PORT` | 账号 agent / 密码 agent |

快速验证：

```bash
curl http://127.0.0.1:18000/api/health
# 期望：{"status":"ok",...,"database":"connected"}
```

---

## 六、接入真实大模型（可选）

默认 `mock` 模式无需 API Key 即可跑通全流程。接入真实模型：

```bash
sudo nano /opt/enterprise-ai-agent/.env
```

修改：

```ini
LLM_PROVIDER=openai
LLM_API_KEY=sk-你的密钥
LLM_MODEL=gpt-4o-mini
```

保存后重启：

```bash
bash /opt/enterprise-ai-agent/ops.sh restart
```

> 生产环境务必把 PostgreSQL 和 n8n 的默认密码改掉。`.env` 在首次部署时已自动设为 `chmod 600`。

---

## 七、日常运维（ops.sh）

运维脚本默认操作 `/opt/enterprise-ai-agent`，**在任意目录都能调用**：

| 命令 | 作用 |
| --- | --- |
| `bash /opt/enterprise-ai-agent/ops.sh status` | 查看所有容器运行状态 |
| `bash /opt/enterprise-ai-agent/ops.sh logs` | 查看全部实时日志（Ctrl+C 退出） |
| `bash /opt/enterprise-ai-agent/ops.sh logs backend` | 只看后端日志 |
| `bash /opt/enterprise-ai-agent/ops.sh restart` | 重启所有服务 |
| `bash /opt/enterprise-ai-agent/ops.sh stop` | 停止并移除容器（数据库数据保留） |
| `bash /opt/enterprise-ai-agent/ops.sh start` | 启动已停的服务 |
| `bash /opt/enterprise-ai-agent/ops.sh health` | 调用健康检查接口 |
| `bash /opt/enterprise-ai-agent/ops.sh diagnose` | **一键自检**：容器状态、5 个服务可达性、端口监听、防火墙、错误日志（别名 `doctor`）。**任何服务访问不了先跑这个** |
| `bash /opt/enterprise-ai-agent/ops.sh backup` | 备份数据库到安装目录下的 `backups/` |
| `bash /opt/enterprise-ai-agent/ops.sh shell backend` | 进入后端容器内部 |

也可以先 `cd /opt/enterprise-ai-agent` 再简写 `bash ops.sh status`。

> **排障第一步**：`bash /opt/enterprise-ai-agent/ops.sh diagnose` 会一次收集容器状态、各服务内部健康检查、宿主机端口监听、防火墙放行情况和近期错误日志，按 `[OK]/[FAIL]` 直接定位是哪一层的问题，不用再逐个命令手工排查。

### 数据备份与恢复

备份：

```bash
bash /opt/enterprise-ai-agent/ops.sh backup
# 生成 /opt/enterprise-ai-agent/backups/db_YYYYMMDD_HHMMSS.sql.gz
```

恢复：

```bash
cd /opt/enterprise-ai-agent
gunzip -c backups/db_xxx.sql.gz | \
  docker compose exec -T postgres psql -U agent -d agent_db
```

---

## 八、常见问题排查

**Q1：deploy.sh 报 `permission denied while trying to connect to the Docker daemon`**
当前用户不在 docker 组。执行 `sudo usermod -aG docker $USER`，重新登录 SSH 后再运行。

**Q2：后端容器起不来**
```bash
bash /opt/enterprise-ai-agent/ops.sh logs backend
```
常见原因：数据库连接串错误、依赖构建失败。检查 `.env` 与 `docker-compose.yml` 的 `DATABASE_URL`。

**Q3：数据库健康检查一直超时**
```bash
bash /opt/enterprise-ai-agent/ops.sh logs postgres
```
确认 15432 端口未被占用、镜像正常拉取。若报 `registry-1.docker.io timeout`，是 Docker Hub 直连失败，见 Q11 配置镜像加速。

**Q4：改了代码后如何生效**
```bash
cd /opt/enterprise-ai-agent && bash deploy.sh
# 或单独重建某个服务
docker compose up -d --build backend
docker compose up -d --build frontend
```
前端为生产构建（多阶段 Dockerfile 编译后由 Nginx 托管），改前端代码后需 `up -d --build frontend` 重新构建镜像，不会热更新。前端通过 Nginx 把 `/api` 反代到后端容器（容器内走 `backend:8000`，与宿主机端口无关）。

**Q5：虚拟机重启后服务会自动起来吗**
会。所有服务都配置了 `restart: unless-stopped`，Docker 开机自启后容器自动恢复。

**Q6：如何彻底卸载**
```bash
cd /opt/enterprise-ai-agent && docker compose down -v   # 注意：-v 会删除数据库卷，数据丢失
```

**Q7：改了 EAI_PREFIX 前缀后，旧容器还在**
旧前缀的容器和网络会变成"孤儿"，需要手动清理一次（确认不再需要后执行）：
```bash
docker ps -a --format '{{.Names}}'
docker rm -f OLD-backend OLD-frontend OLD-postgres OLD-redis OLD-n8n
docker network rm OLD_eai-net
```
数据卷 `OLD_pgdata` 建议先备份再删，避免丢失历史数据。

**Q8：deploy.sh 提示容器名冲突**
说明虚拟机上已有同名容器且不属于本项目。按提示编辑 `/opt/enterprise-ai-agent/.env` 的 `EAI_PREFIX` 换成独一无二的值。如果是本项目自己建的容器，脚本会自动识别并原地更新，不会报这个错。

**Q9：安装目录提示不可写 / `sudo chown` 失败**
请确认当前用户在 sudoers 里。也可以提前手动准备目录：
```bash
sudo mkdir -p /opt/enterprise-ai-agent
sudo chown -R "$USER" /opt/enterprise-ai-agent
```

**Q10：能不能装到别的目录**
可以，`bash deploy.sh /data/ai-agent` 或 `EAI_INSTALL_DIR=/data/ai-agent bash deploy.sh`。对应运维时也要带同样的目录：`EAI_INSTALL_DIR=/data/ai-agent bash ops.sh status`。

**Q11：镜像拉取报 `Get "https://registry-1.docker.io/v2/": Client.Timeout exceeded`**
Docker Hub 直连超时（国内网络常见）。`deploy.sh` 在步骤 1.5 会**自动配置镜像加速并重启 Docker**，无需手动处理：
- 若已配置阿里云专属加速地址（见下），阿里云源置顶、公共源兜底；
- 未配置时用公共源（DaoCloud / 毫秒 / 轩辕）兜底；
- 想跳过自动配置：部署前 `export EAI_SKIP_MIRROR=1`。

**Q12：如何改用阿里云镜像加速（推荐，更稳）**
阿里云加速地址是**每个账号专属**的（`https://xxxxxx.mirror.aliyuncs.com`），没有通用公共地址。获取与配置：

```bash
# 1. 登录阿里云控制台 → 容器镜像服务 ACR → 镜像工具 → 镜像加速器 → 复制专属地址
# 2. 填入安装目录的 .env
sudo nano /opt/enterprise-ai-agent/.env
# 增加一行（换成你自己的地址）：
ALIYUN_MIRROR=https://xxxxxx.mirror.aliyuncs.com

# 3. 重新执行 deploy.sh，脚本会把它写入 /etc/docker/daemon.json 并置顶、重启 Docker
cd /opt/enterprise-ai-agent && bash deploy.sh
```

验证：`docker info | grep -A5 "Registry Mirrors"` 能看到阿里云地址即生效。
> 注：Docker 安装包本身也已改用阿里云软件源（`mirrors.aliyun.com/docker-ce`），安装阶段同样走国内网络。

**Q13：后端构建报 `No matching distribution found for uvicorn==0.34.0` / `from versions: none` / `HTTP error 403`**
这些都是**源的问题，不是版本写错**。已内置国内源：
- 后端 pip：**阿里云单源** `https://mirrors.aliyun.com/pypi/simple/`；
- 前端 `npm ci`：`https://registry.npmmirror.com`（npm 10 会自动替换 lock 文件里的官方 resolved 地址）。

> **为什么必须单源**：pip 的 `--extra-index-url` 不是"主源挂了才用备源"的故障转移，而是并行查询所有源、合并候选。只要其中任一源对某个包返回 403 或超时，整个安装就失败。曾加清华源做兜底，结果清华对云服务器 IP 返回 403，导致 `fastapi` 安装失败——所以已移除，**只保留阿里云单源**。切勿再加第二个 pip 源。

如需改用企业私有源，只改 `PIP_INDEX_URL` 这一个值（在安装目录 `.env` 里覆盖），然后**重新构建**（build args 只在构建时生效）：

```bash
PIP_INDEX_URL=https://你的私有源/simple/
NPM_REGISTRY=https://你的私有npm源
```
```bash
cd /opt/enterprise-ai-agent && bash deploy.sh   # 会触发重新 build
```
若阿里云临时限速，可把 `PIP_INDEX_URL` 换成华为源 `https://repo.huaweicloud.com/repository/pypi/simple/`（仍保持单源）。

**Q14：升级后新端口没生效，仍提示 `6379 已被占用`**
`deploy.sh` 按设计**不覆盖已有 `.env`**（保护你填过的 API Key 等配置）。旧 `.env` 里仍是老端口，需手动更新一次：

```bash
cd /opt/enterprise-ai-agent
sed -i \
  -e 's/^BACKEND_PORT=.*/BACKEND_PORT=18000/' \
  -e 's/^FRONTEND_PORT=.*/FRONTEND_PORT=15173/' \
  -e 's/^POSTGRES_PORT=.*/POSTGRES_PORT=15432/' \
  -e 's/^REDIS_PORT=.*/REDIS_PORT=16379/' \
  -e 's/^N8N_PORT=.*/N8N_PORT=15678/' .env
bash deploy.sh
```

> 提醒：已运行过的容器会保留旧的端口映射，`deploy.sh` 重跑时 Compose 会自动重建受影响容器；若个别容器仍用旧端口，用 `docker compose up -d --force-recreate` 强制重建。

**Q15：postgres 启动失败，日志报 `could not write to file "postmaster.pid": Operation not permitted`**
是 `Operation not permitted`（EPERM，内核层拦截），**不是** `Permission denied`（EACCES，文件权限），所以 chmod/chown 无效。根因是 CentOS 7 自带的 `libseccomp` 版本过旧（2.3.1），与新版 Docker（26.x）默认 seccomp 策略冲突，拦截了 postgres 写 PID 文件 / WAL 段所需的系统调用。

已在 `docker-compose.yml` 给 **postgres 和 n8n** 都加了 `security_opt: - seccomp:unconfined`（仅这两个容器，不影响宿主机安全）。n8n 若报 `SQLITE_IOERR: disk I/O error` 无法初始化数据库，也是同一病根（新版镜像的 fcntl/pwritev2 被老 seccomp 拦截），已一并解决。若仍失败，说明是其它内核限制，可升级 libseccomp 后重试：

```bash
sudo yum update -y libseccomp && sudo systemctl restart docker
```

因失败部署会留下半初始化的数据库目录，修好后建议先 `docker compose down -v` 清掉数据卷再重跑（首次部署无业务数据，可安全删除）。

**Q16：某个服务"访问不了"，怎么系统性定位？**
先跑一键诊断，它会按层给出结论：

```bash
bash /opt/enterprise-ai-agent/ops.sh diagnose
```

然后按诊断结果对号入座：

| 诊断现象 | 根因 | 处理 |
| --- | --- | --- |
| 容器内 `[FAIL]`，但日志无错 | 服务仍在启动中 | 等 30~60 秒（n8n 首次初始化 SQLite 较慢）再跑一次 |
| n8n `[FAIL]` + 日志 `SQLITE_IOERR` | 老 seccomp 拦截（见 Q15） | 确认 compose 有 `seccomp:unconfined`，`docker compose up -d --force-recreate n8n` |
| 容器内 `[OK]`、外部连不上 | 防火墙或端口写错 | `firewall-cmd` 放行对应端口；确认客户端连的是新端口段（15432/15678 等，非默认值） |
| pgsql 报 `authentication method 10 not supported` | 老客户端不支持 scram-sha-256 | 换新版客户端，或改用 md5 认证 |
| 浏览器打不开 pgsql `:15432` | PostgreSQL 不是 HTTP 服务 | 用 Navicat/DBeaver/psql 等数据库客户端连接 |

> 注意：浏览器只能打开 HTTP 服务（API /docs、前端、n8n）；**PostgreSQL 和 Redis 是 TCP 服务，浏览器本来就打不开**，这不是故障。

---

## 九、文件清单

| 文件 | 用途 |
| --- | --- |
| `deploy.sh` | 一键部署脚本（默认装到 `/opt/enterprise-ai-agent`，可重复执行） |
| `ops.sh` | 日常运维脚本（默认操作 `/opt/enterprise-ai-agent`） |
| `docker-compose.yml` | 5 服务编排（backend/frontend/postgres/redis/n8n） |
| `backend/Dockerfile` | 后端镜像构建 |
| `frontend/Dockerfile` | 前端多阶段构建（Node 编译 → Nginx 托管） |
| `frontend/nginx.conf` | 前端静态托管 + `/api` 反代到后端容器 |
| `.env.example` | 环境变量模板 |
| `DEPLOY_LINUX.md` | 本文档 |

---

## 十、说明

部署采用 Docker Compose 编排：后端、前端均为本地构建的镜像（前端多阶段构建，编译后由 Nginx 托管并反代 `/api`），postgres/redis/n8n 用官方镜像。改代码后执行 `bash deploy.sh` 或 `docker compose up -d --build` 重新构建；前端为生产静态资源，不会热更新。
