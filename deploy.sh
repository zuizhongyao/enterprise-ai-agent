#!/usr/bin/env bash
# ============================================================
# Enterprise AI Agent — Linux 一键部署脚本
# 适用：Ubuntu 20.04+ / Debian 11+ / CentOS 7+ 虚拟机
#
# 默认安装目录：/opt/enterprise-ai-agent
# 一键部署（任选一种）：
#   bash deploy.sh                          # 装到默认目录
#   bash deploy.sh /data/eai                # 用第一个参数指定目录
#   EAI_INSTALL_DIR=/data/eai bash deploy.sh
#
# 可重复执行：已有容器原地更新，已有 .env / data / logs / backups 不会被覆盖。
# ============================================================
set -euo pipefail

# ---------- 颜色与日志 ----------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
log()  { echo -e "${GREEN}[✔]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[✘]${NC} $*" >&2; }
step() { echo -e "\n${YELLOW}========== $* ==========${NC}"; }

# 从 .env 读取单个变量（缺字段时不报错，返回默认值）。提前定义供各步骤复用。
read_env() {
    local key="$1" default="$2" value
    # 取最后一次赋值：用户在 .env 末尾追加/覆盖时以最后一行生效
    value=$(grep -E "^${key}=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2) || true
    printf '%s' "${value:-$default}"
}
ENV_FILE=".env"

# ---------- 0. 确定安装目录 ----------
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
INSTALL_INPUT="${1:-${EAI_INSTALL_DIR:-/opt/enterprise-ai-agent}}"
case "$INSTALL_INPUT" in
    /*) INSTALL_DIR="$INSTALL_INPUT" ;;
    *)  INSTALL_DIR="$(pwd)/$INSTALL_INPUT" ;;
esac

step "0/8 准备安装目录"
log "脚本所在目录：$SRC_DIR"
log "目标安装目录：$INSTALL_DIR"

if [ "$EUID" -eq 0 ]; then
    warn "检测到 root 用户运行。生产环境建议用非 root 用户 + sudo。"
    AS_ROOT=""
else
    AS_ROOT="sudo"
fi

# /opt 通常属 root，创建目录可能需要 sudo
if [ ! -d "$INSTALL_DIR" ]; then
    log "创建安装目录（如提示请输入 sudo 密码）..."
    $AS_ROOT mkdir -p "$INSTALL_DIR"
fi
INSTALL_DIR="$(cd "$INSTALL_DIR" && pwd)"

# 脚本不在安装目录时，把项目文件同步过去（保留目标目录已有的状态文件）
if [ "$SRC_DIR" != "$INSTALL_DIR" ]; then
    step "0.5/8 同步项目文件到安装目录"
    EXCLUDES=(
        --exclude='.git'          --exclude='./.git'
        --exclude='.venv'         --exclude='./.venv'
        --exclude='__pycache__'   --exclude='./__pycache__'
        --exclude='*.pyc'
        --exclude='node_modules'  --exclude='./node_modules'
        --exclude='dist'          --exclude='./dist'
        --exclude='.pytest_cache' --exclude='./.pytest_cache'
        --exclude='.env'          --exclude='./.env'
        --exclude='data'          --exclude='./data'
        --exclude='logs'          --exclude='./logs'
        --exclude='backups'       --exclude='./backups'
    )
    # 防止目标目录恰好在源目录内部时把自己也打包进去
    case "$INSTALL_DIR" in
        "$SRC_DIR"/*) EXCLUDES+=(--exclude="${INSTALL_DIR#"$SRC_DIR"/}") ;;
    esac
    (cd "$SRC_DIR" && tar "${EXCLUDES[@]}" -cf - .) | (cd "$INSTALL_DIR" && tar -xf -)
    log "项目文件已同步（已有 .env / data / logs / backups 保持原样）"
else
    log "脚本已在安装目录内，原地部署"
fi

if [ ! -w "$INSTALL_DIR" ]; then
    warn "当前用户对安装目录不可写，修正属主为 $(id -un):$(id -gn) ..."
    $AS_ROOT chown -R "$(id -un):$(id -gn)" "$INSTALL_DIR"
fi

cd "$INSTALL_DIR"
log "工作目录：$(pwd)"

# ---------- 1. 安装 Docker ----------
step "1/8 检查并安装 Docker"
if command -v docker >/dev/null 2>&1; then
    log "Docker 已安装：$(docker --version)"
else
    warn "未检测到 Docker，开始安装..."
    if command -v apt-get >/dev/null 2>&1; then
        $AS_ROOT apt-get update -y
        $AS_ROOT apt-get install -y ca-certificates curl gnupg
        $AS_ROOT install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://mirrors.aliyun.com/docker-ce/linux/ubuntu/gpg | $AS_ROOT gpg --dearmor -o /etc/apt/keyrings/docker.gpg
        $AS_ROOT chmod a+r /etc/apt/keyrings/docker.gpg
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://mirrors.aliyun.com/docker-ce/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
            | $AS_ROOT tee /etc/apt/sources.list.d/docker.list >/dev/null
        $AS_ROOT apt-get update -y
        $AS_ROOT apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    elif command -v yum >/dev/null 2>&1; then
        $AS_ROOT yum install -y yum-utils
        $AS_ROOT yum-config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo
        $AS_ROOT yum install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    else
        err "无法识别系统包管理器，请手动安装 Docker：https://docs.docker.com/engine/install/"
        exit 1
    fi
    $AS_ROOT systemctl enable --now docker 2>/dev/null || true
    log "Docker 安装完成"
fi

# 当前用户能否免 sudo 使用 docker
if ! docker info >/dev/null 2>&1; then
    warn "当前用户无权访问 Docker，尝试加入 docker 组..."
    $AS_ROOT usermod -aG docker "$(id -un)" || true
    warn "已加入 docker 组。本次部署继续用 sudo 调用 Docker；想免 sudo 请重新登录 SSH。"
    DOCKER_SUDO="$AS_ROOT"
else
    DOCKER_SUDO=""
fi

# ---------- 1.5 配置 Docker 镜像加速（国内网络必配） ----------
step "1.5/8 配置 Docker 镜像加速"
DAEMON_JSON="/etc/docker/daemon.json"
# 公共兜底源（2026-11 实测仍存活）。阿里云加速为每账号专属地址，需在 .env 里配置 ALIYUN_MIRROR
PUBLIC_MIRRORS="https://docker.m.daocloud.io,https://docker.1ms.run,https://docker.xuanyuan.me,https://dockerproxy.net"
# 读取用户在 .env 里填写的阿里云专属加速地址（形如 https://xxxx.mirror.aliyuncs.com）
ALIYUN_MIRROR=$(read_env ALIYUN_MIRROR "" 2>/dev/null || true)
if [ -n "$ALIYUN_MIRROR" ]; then
    EAI_DOCKER_MIRRORS="${ALIYUN_MIRROR},${PUBLIC_MIRRORS}"
    log "使用阿里云专属镜像加速：$ALIYUN_MIRROR（公共源作为兜底）"
else
    EAI_DOCKER_MIRRORS="${EAI_DOCKER_MIRRORS:-$PUBLIC_MIRRORS}"
    warn "未配置阿里云专属加速地址（ALIYUN_MIRROR），暂用公共镜像源"
    warn "建议：登录阿里云控制台 → 容器镜像服务 → 镜像加速器，复制专属地址填入 .env 的 ALIYUN_MIRROR"
fi
MIRROR_CHANGED=0

# 用 python3 合并写入 daemon.json，保留用户已有的其他配置项
write_mirrors_config() {
    local cfg="$1" tmp="$2" mirrors_arg="$3"
    $AS_ROOT python3 - "$cfg" "$tmp" "$mirrors_arg" <<'PYEOF'
import json, sys
cfg_path, tmp_path, mirror_arg = sys.argv[1], sys.argv[2], sys.argv[3]
data = {}
try:
    with open(cfg_path, encoding="utf-8") as f:
        text = f.read().strip()
    if text:
        data = json.loads(text)
except Exception:
    data = {}
mirrors = [m.strip() for m in mirror_arg.split(",") if m.strip()]
old = data.get("registry-mirrors")
if isinstance(old, list) and old:
    merged = []
    for m in mirrors + old:
        if m not in merged:
            merged.append(m)
    data["registry-mirrors"] = merged
else:
    data["registry-mirrors"] = mirrors
with open(tmp_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
PYEOF
}

if [ "${EAI_SKIP_MIRROR:-0}" = "1" ]; then
    warn "已设置 EAI_SKIP_MIRROR=1，跳过镜像加速配置"
elif [ -n "$ALIYUN_MIRROR" ] || { [ -f "$DAEMON_JSON" ] && grep -q 'registry-mirrors' "$DAEMON_JSON" 2>/dev/null; }; then
    # 显式配置阿里云时必须重写以置顶；否则已有配置则保留
    if [ -n "$ALIYUN_MIRROR" ]; then
        log "显式配置阿里云加速，更新 $DAEMON_JSON（阿里云置顶）"
    else
        log "检测到已配置 registry-mirrors，保留现有配置"
        MIRROR_CHANGED=0
    fi
    if [ -n "$ALIYUN_MIRROR" ]; then
        if [ -f "$DAEMON_JSON" ]; then
            $AS_ROOT cp "$DAEMON_JSON" "${DAEMON_JSON}.bak.$(date +%Y%m%d%H%M%S)" 2>/dev/null || true
        fi
        $AS_ROOT mkdir -p /etc/docker
        TMP_JSON="${DAEMON_JSON}.eai.$$"
        if command -v python3 >/dev/null 2>&1 && write_mirrors_config "$DAEMON_JSON" "$TMP_JSON" "$EAI_DOCKER_MIRRORS" && [ -s "$TMP_JSON" ]; then
            $AS_ROOT mv "$TMP_JSON" "$DAEMON_JSON"
            MIRROR_CHANGED=1
        else
            err "写入阿里云加速失败（缺少 python3？），请手动编辑 $DAEMON_JSON"
            exit 1
        fi
        if [ "$MIRROR_CHANGED" -eq 1 ]; then
            if command -v systemctl >/dev/null 2>&1; then
                $AS_ROOT systemctl daemon-reload 2>/dev/null || true
                $AS_ROOT systemctl restart docker
            elif command -v service >/dev/null 2>&1; then
                $AS_ROOT service docker restart
            fi
            log "阿里云镜像加速已生效"
        fi
    fi
else
    warn "未检测到镜像加速，自动配置 Docker Hub 镜像源..."
    # 备份已有配置，避免破坏 data-root / insecure-registries 等设置
    if [ -f "$DAEMON_JSON" ]; then
        $AS_ROOT cp "$DAEMON_JSON" "${DAEMON_JSON}.bak.$(date +%Y%m%d%H%M%S)" 2>/dev/null || true
    fi
    $AS_ROOT mkdir -p /etc/docker

    if command -v python3 >/dev/null 2>&1 && write_mirrors_config "$DAEMON_JSON" "${DAEMON_JSON}.eai.$$" "$EAI_DOCKER_MIRRORS" && [ -s "${DAEMON_JSON}.eai.$$" ]; then
        $AS_ROOT mv "${DAEMON_JSON}.eai.$$" "$DAEMON_JSON"
        MIRROR_CHANGED=1
    elif [ ! -f "$DAEMON_JSON" ]; then
        # 无 python3 且无现成配置：直接写标准模板
        $AS_ROOT tee "$DAEMON_JSON" >/dev/null <<'EOF2'
{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://docker.1ms.run",
    "https://docker.xuanyuan.me",
    "https://dockerproxy.net"
  ]
}
EOF2
        MIRROR_CHANGED=1
    else
        err "无法自动写入 $DAEMON_JSON（缺少 python3 且文件已存在）"
        err "请手动添加 registry-mirrors 后重试，或设置 EAI_SKIP_MIRROR=1 跳过"
        exit 1
    fi

    if [ "$MIRROR_CHANGED" -eq 1 ]; then
        log "镜像加速已写入 $DAEMON_JSON"
        if command -v systemctl >/dev/null 2>&1; then
            $AS_ROOT systemctl daemon-reload 2>/dev/null || true
            $AS_ROOT systemctl restart docker
        elif command -v service >/dev/null 2>&1; then
            $AS_ROOT service docker restart
        else
            warn "无法自动重启 Docker，请手动执行：systemctl restart docker"
        fi
        log "Docker 已重启，镜像加速生效（若本机有其他容器会短暂中断）"
    fi
fi

# ---------- 2. 检查 Docker Compose ----------
step "2/8 检查 Docker Compose"
if $DOCKER_SUDO docker compose version >/dev/null 2>&1; then
    COMPOSE="$DOCKER_SUDO docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="$DOCKER_SUDO docker-compose"
else
    err "未找到 Docker Compose，请安装 docker-compose-plugin"
    exit 1
fi
COMPOSE="${COMPOSE# }"
log "Compose 命令：$COMPOSE"

# ---------- 3. 配置环境变量 ----------
step "3/8 配置环境变量"
if [ ! -f .env ]; then
    cp .env.example .env
    log "已从 .env.example 生成 .env（默认 mock 模型，零成本可启动）"
    warn "如需接入真实大模型，请编辑 .env 设置 LLM_PROVIDER 和 LLM_API_KEY"
else
    log ".env 已存在，保留现有配置"
fi
chmod 600 .env 2>/dev/null || true

# ---------- 4. 目录与命名/端口冲突预检 ----------
step "4/8 创建目录并检查命名与端口冲突"
mkdir -p logs data
log "目录就绪：logs/ data/"

PREFIX=$(read_env EAI_PREFIX eaiagent)
BACKEND_PORT=$(read_env BACKEND_PORT 18000)
FRONTEND_PORT=$(read_env FRONTEND_PORT 15173)
POSTGRES_PORT=$(read_env POSTGRES_PORT 15432)
REDIS_PORT=$(read_env REDIS_PORT 16379)
N8N_PORT=$(read_env N8N_PORT 15678)

# 旧版 .env（第一版复制来的）仍是旧默认端口，会与宿主已有服务冲突、导致容器
# 绑定失败。这里自动把"恰好等于旧默认值"的端口迁移到新端口段；用户自定义的
# 其它值一律不动。迁移前备份 .env，迁移后同步更新内存变量供后续检查使用。
OLD_NEW_PORTS="BACKEND_PORT:8000:18000 FRONTEND_PORT:5173:15173 POSTGRES_PORT:5432:15432 REDIS_PORT:6379:16379 N8N_PORT:5678:15678"
PORT_MIGRATED=0
for item in $OLD_NEW_PORTS; do
    key=$(printf '%s' "$item" | cut -d: -f1)
    old=$(printf '%s' "$item" | cut -d: -f2)
    new=$(printf '%s' "$item" | cut -d: -f3)
    cur=$(read_env "$key" "")
    if [ "$cur" = "$old" ]; then
        if [ "$PORT_MIGRATED" -eq 0 ]; then
            cp -p .env ".env.bak.$(date +%Y%m%d%H%M%S)" 2>/dev/null || true
            PORT_MIGRATED=1
        fi
        if grep -qE "^${key}=" .env 2>/dev/null; then
            sed -i -E "s|^${key}=.*|${key}=${new}|" .env
        else
            printf '%s=%s\n' "$key" "$new" >> .env
        fi
        log "端口 $key 从旧默认值 $old 自动迁移到 $new"
        case "$key" in
            BACKEND_PORT)  BACKEND_PORT=$new;;
            FRONTEND_PORT) FRONTEND_PORT=$new;;
            POSTGRES_PORT) POSTGRES_PORT=$new;;
            REDIS_PORT)    REDIS_PORT=$new;;
            N8N_PORT)      N8N_PORT=$new;;
        esac
    fi
done
if [ "$PORT_MIGRATED" -eq 1 ]; then
    warn "已自动迁移旧默认端口到新端口段，原 .env 已备份为 .env.bak.*"
    warn "如确实要用旧端口，请编辑 .env 后重跑 bash deploy.sh"
fi

CONFLICT=0

# 判断同名容器是否属于本安装目录的 compose 项目（重复部署不应误报冲突）
is_our_container() {
    local cname="$1" wd
    wd="$($DOCKER_SUDO docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$cname" 2>/dev/null || true)"
    [ "$wd" = "$INSTALL_DIR" ]
}

for svc in backend frontend postgres redis n8n; do
    cname="${PREFIX}-${svc}"
    if $DOCKER_SUDO docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx "$cname"; then
        if is_our_container "$cname"; then
            log "发现本项目已有容器 $cname，将原地更新"
        else
            err "容器名冲突：$cname 已存在且不属于本项目（$INSTALL_DIR）"
            CONFLICT=1
        fi
    fi
done

check_port() {
    local p=$1
    if command -v ss >/dev/null 2>&1; then
        ss -H -ltnp 2>/dev/null | grep -qE ":${p}[[:space:]]" && return 0
    elif command -v netstat >/dev/null 2>&1; then
        netstat -tlnp 2>/dev/null | grep -qE ":${p}[[:space:]]" && return 0
    fi
    return 1
}
for p in "$BACKEND_PORT" "$FRONTEND_PORT" "$POSTGRES_PORT" "$REDIS_PORT" "$N8N_PORT"; do
    if check_port "$p"; then
        warn "宿主机端口 $p 已被占用（若为本项目旧容器可忽略，否则请修改 $INSTALL_DIR/.env 端口）"
    fi
done

if [ "$CONFLICT" -eq 1 ]; then
    err "检测到命名冲突，已中止部署以免覆盖你已有的容器。"
    err "请编辑 $INSTALL_DIR/.env 中的 EAI_PREFIX（例如 eaiagent_prod / eai_demo），然后重新运行 bash deploy.sh"
    exit 1
fi
log "命名检查通过（前缀：$PREFIX，安装目录：$INSTALL_DIR）"

# ---------- 5. 构建并启动服务 ----------
step "5/8 构建镜像并启动所有服务"
# 只预拉第三方镜像（backend/frontend 由 --build 本地构建）
$COMPOSE pull postgres redis n8n 2>/dev/null || warn "部分第三方镜像预拉取失败，将以本地/构建方式继续"
$COMPOSE up -d --build
log "容器已启动（后端/前端为本地构建镜像）"

# ---------- 6. 等待健康 ----------
step "6/8 等待数据库与后端就绪"
echo -n "等待 postgres..."
for i in $(seq 1 30); do
    if $COMPOSE exec -T postgres pg_isready -U agent -d agent_db >/dev/null 2>&1; then
        log " PostgreSQL 就绪"
        break
    fi
    echo -n "."
    sleep 2
    if [ "$i" -eq 30 ]; then
        err "数据库启动超时，请查看日志：$COMPOSE logs postgres"
        exit 1
    fi
done

echo -n "等待 backend..."
for i in $(seq 1 30); do
    # 容器内后端固定监听 8000，不能用宿主机映射端口
    if $COMPOSE exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=2)" >/dev/null 2>&1; then
        log " Backend 就绪"
        break
    fi
    echo -n "."
    sleep 2
    if [ "$i" -eq 30 ]; then
        warn "后端健康检查超时，请查看：$COMPOSE logs backend"
    fi
done

# 等待前端（nginx）就绪
echo -n "等待 frontend..."
for i in $(seq 1 30); do
    if $COMPOSE exec -T frontend wget -qO- http://127.0.0.1/healthz >/dev/null 2>&1; then
        log " Frontend 就绪"
        break
    fi
    echo -n "."
    sleep 2
    if [ "$i" -eq 30 ]; then
        warn "前端健康检查超时，请查看：$COMPOSE logs frontend"
    fi
done

# 等待 n8n 就绪（容器内固定 5678）。n8n 崩在 SQLITE_IOERR/循环重启时这里能自检出来，
# 避免"脚本报成功但实际访问不了"。n8n 2.x 首次启动要初始化 SQLite，给足 60 秒。
N8N_READY=0
echo -n "等待 n8n..."
for i in $(seq 1 30); do
    if $COMPOSE exec -T n8n wget -qO- http://127.0.0.1:5678/healthz >/dev/null 2>&1; then
        log " n8n 就绪"
        N8N_READY=1
        break
    fi
    echo -n "."
    sleep 2
    if [ "$i" -eq 30 ]; then
        warn "n8n 健康检查超时！常见原因：CentOS 7 老 seccomp 拦截（应已配置 seccomp:unconfined）或 SQLite 初始化失败。"
        warn "排查：$COMPOSE logs --tail=40 n8n  或  bash $INSTALL_DIR/ops.sh diagnose"
    fi
done

# ---------- 7. 初始化业务数据 ----------
step "7/8 初始化模拟业务数据（幂等）"
$COMPOSE exec -T backend python scripts/seed_data.py 2>/dev/null | tail -3 || warn "数据初始化跳过（可能已存在）"

# ---------- 8. 完成 ----------
step "8/8 部署完成"
IP=$(hostname -I 2>/dev/null | awk '{print $1}' || true); IP="${IP:-127.0.0.1}"
if [ "$N8N_READY" -eq 0 ]; then
    warn "注意：n8n 未通过就绪检查（其余服务正常）。请按上方提示排查，或跑 bash $INSTALL_DIR/ops.sh diagnose。"
fi
cat <<EOF

${GREEN}Enterprise AI Agent 已部署！${NC}

  安装目录：$INSTALL_DIR
  命名空间：$PREFIX
  容器：${PREFIX}-backend / -frontend / -postgres / -redis / -n8n

  服务访问地址：
    • API 文档       http://${IP}:${BACKEND_PORT}/docs
    • 健康检查       http://${IP}:${BACKEND_PORT}/api/health
    • 前端 Dashboard http://${IP}:${FRONTEND_PORT}
    • n8n 自动化     http://${IP}:${N8N_PORT}  (免登录)
    • PostgreSQL     ${IP}:${POSTGRES_PORT}  (agent/agent)

  提示：若某项访问不了，先跑 bash $INSTALL_DIR/ops.sh diagnose 一键自检（含容器状态/日志/端口）。

  常用运维命令（在任意目录执行均可）：
    • bash $INSTALL_DIR/ops.sh status
    • bash $INSTALL_DIR/ops.sh logs
    • bash $INSTALL_DIR/ops.sh restart
    • bash $INSTALL_DIR/ops.sh backup
    • bash $INSTALL_DIR/ops.sh stop

EOF
log "建议下一步：编辑 $INSTALL_DIR/.env 接入真实模型 → bash $INSTALL_DIR/ops.sh restart → 在 /docs 测试接口"
