#!/usr/bin/env bash
# ============================================================
# Enterprise AI Agent — 运维脚本
# 默认操作目录：/opt/enterprise-ai-agent（可用 EAI_INSTALL_DIR 覆盖）
# 用法：bash /opt/enterprise-ai-agent/ops.sh {status|logs|restart|stop|start|backup|health|diagnose|shell}
# ============================================================
set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
log()  { echo -e "${GREEN}[✔]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }

# ---------- 定位安装目录 ----------
INSTALL_DIR="${EAI_INSTALL_DIR:-/opt/enterprise-ai-agent}"
if [ -f "$INSTALL_DIR/docker-compose.yml" ]; then
    cd "$INSTALL_DIR"
else
    APP_DIR="$(cd "$(dirname "$0")" && pwd)"
    if [ -f "$APP_DIR/docker-compose.yml" ]; then
        warn "未找到 $INSTALL_DIR，回退到脚本所在目录：$APP_DIR"
        cd "$APP_DIR"
    else
        echo "找不到 docker-compose.yml，请检查安装目录或设置 EAI_INSTALL_DIR" >&2
        exit 1
    fi
fi

# 若当前用户无权访问 docker 则加 sudo
SHELL_CMD=""
if ! docker info >/dev/null 2>&1; then SHELL_CMD="sudo"; fi

if $SHELL_CMD docker compose version >/dev/null 2>&1; then
    COMPOSE="$SHELL_CMD docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="$SHELL_CMD docker-compose"
else
    echo "未找到 Docker Compose"; exit 1
fi
COMPOSE="${COMPOSE# }"

# 读取命名空间前缀用于展示
PREFIX=$(grep -E '^EAI_PREFIX=' .env 2>/dev/null | tail -1 | cut -d= -f2 || true); PREFIX="${PREFIX:-eaiagent}"

case "${1:-}" in
    status)
        echo -e "${CYAN}=== 容器状态（命名空间：$PREFIX，目录：$(pwd)）===${NC}"
        $COMPOSE ps
        ;;
    logs)
        SERVICE="${2:-}"
        echo -e "${CYAN}=== 实时日志 (Ctrl+C 退出) ===${NC}"
        if [ -n "$SERVICE" ]; then $COMPOSE logs -f "$SERVICE"; else $COMPOSE logs -f --tail=100; fi
        ;;
    restart)
        echo -e "${GREEN}重启所有服务...${NC}"
        $COMPOSE restart
        $COMPOSE ps
        ;;
    stop)
        echo -e "${RED}停止所有服务...${NC}"
        $COMPOSE down
        ;;
    start)
        echo -e "${GREEN}启动所有服务...${NC}"
        $COMPOSE up -d
        $COMPOSE ps
        ;;
    backup)
        STAMP=$(date +%Y%m%d_%H%M%S)
        mkdir -p backups
        echo -e "${GREEN}备份数据库到 $(pwd)/backups/db_${STAMP}.sql.gz ...${NC}"
        $COMPOSE exec -T postgres pg_dump -U agent agent_db | gzip > "backups/db_${STAMP}.sql.gz"
        echo -e "${GREEN}备份完成：$(pwd)/backups/db_${STAMP}.sql.gz${NC}"
        ;;
    health)
        echo -e "${CYAN}=== 健康检查 ===${NC}"
        $COMPOSE exec -T backend python -c "
import urllib.request, json
r = urllib.request.urlopen('http://localhost:8000/api/health', timeout=3)
print(json.dumps(json.load(r), ensure_ascii=False, indent=2))
"
        ;;
    diagnose|doctor)
        # 一键诊断：把排障常用的分散信息一次收集齐，避免来回贴日志。
        # set -e 下每个可能失败的探测都必须 || true 兜底，保证诊断跑完整。
        RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
        ok()   { echo -e "  ${GREEN}[OK]${NC}   $*"; }
        bad()  { echo -e "  ${RED}[FAIL]${NC} $*"; }
        info() { echo -e "  ${YELLOW}[INFO]${NC} $*"; }
        # 从 .env 读端口（取最后一次赋值，兼容重复键）
        readp() { local v; v=$(grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2) || true; echo "${v:-$2}"; }
        BP=$(readp BACKEND_PORT 18000); FP=$(readp FRONTEND_PORT 15173)
        PP=$(readp POSTGRES_PORT 15432); RP=$(readp REDIS_PORT 16379); NP=$(readp N8N_PORT 15678)

        echo -e "${CYAN}========== 一键诊断 $(date '+%F %T') ==========${NC}"
        echo -e "${CYAN}目录：$(pwd)   命名空间：$PREFIX${NC}"

        echo -e "\n${CYAN}--- 1/5 容器状态 ---${NC}"
        $COMPOSE ps 2>&1 || true

        echo -e "\n${CYAN}--- 2/5 容器内服务可达性 ---${NC}"
        if $COMPOSE exec -T postgres pg_isready -U agent -d agent_db >/dev/null 2>&1; then
            ok "postgres  accepting connections"
        else
            bad "postgres  无响应 → 看日志：$COMPOSE logs --tail=40 postgres"
        fi
        if $COMPOSE exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=3)" >/dev/null 2>&1; then
            ok "backend   /api/health 200"
        else
            bad "backend   健康检查失败 → $COMPOSE logs --tail=40 backend"
        fi
        if $COMPOSE exec -T frontend wget -qO- http://127.0.0.1/healthz >/dev/null 2>&1; then
            ok "frontend  /healthz 200"
        else
            bad "frontend  健康检查失败 → $COMPOSE logs --tail=40 frontend"
        fi
        if $COMPOSE exec -T n8n wget -qO- http://127.0.0.1:5678/healthz >/dev/null 2>&1; then
            ok "n8n       /healthz 200"
        else
            bad "n8n       健康检查失败（常见：CentOS 7 老 seccomp / SQLite IOERR）→ $COMPOSE logs --tail=40 n8n"
        fi
        if $COMPOSE exec -T redis redis-cli ping 2>/dev/null | grep -q 'PONG'; then
            ok "redis     PONG"
        else
            bad "redis     无响应 → $COMPOSE logs --tail=40 redis"
        fi

        echo -e "\n${CYAN}--- 3/5 宿主机端口监听（0.0.0.0/* 表示外部可达）---${NC}"
        if command -v ss >/dev/null 2>&1; then
            ss -ltnp 2>/dev/null | grep -E ":(${BP}|${FP}|${PP}|${RP}|${NP})[[:space:]]" || info "未监听到上述端口"
        elif command -v netstat >/dev/null 2>&1; then
            netstat -ltnp 2>/dev/null | grep -E ":(${BP}|${FP}|${PP}|${RP}|${NP})[[:space:]]" || info "未监听到上述端口"
        else
            info "本机无 ss / netstat，跳过"
        fi

        echo -e "\n${CYAN}--- 4/5 防火墙状态（外部连不上时重点看）---${NC}"
        if command -v firewall-cmd >/dev/null 2>&1; then
            FW=$(firewall-cmd --state 2>/dev/null || echo "not running")
            info "firewalld: $FW"
            if echo "$FW" | grep -qi running; then
                firewall-cmd --list-ports 2>/dev/null | grep -oE "${BP}|${FP}|${PP}|${RP}|${NP}" | sort -u | xargs -r -n1 sh -c 'echo "  已放行端口: $0"' || info "上述业务端口可能未放行"
            fi
        else
            info "无 firewall-cmd（未使用 firewalld）"
        fi

        echo -e "\n${CYAN}--- 5/5 关键错误日志（各容器最近 200 行内的 error/fatal/denied）---${NC}"
        for svc in backend postgres n8n frontend; do
            hits=$($COMPOSE logs --tail=200 "$svc" 2>&1 | grep -iE 'error|fatal|denied|not permitted|IOERR|unhealthy|EACCES' | tail -3 || true)
            if [ -n "$hits" ]; then
                echo -e "  ${YELLOW}[$svc]${NC}"
                echo "$hits" | sed 's/^/    /'
            else
                ok "$svc  近期无错误关键字"
            fi
        done
        echo -e "\n${CYAN}========== 诊断结束 ==========${NC}"
        ;;
    shell)
        SERVICE="${2:-backend}"
        echo -e "${CYAN}进入 $SERVICE 容器 (输入 exit 退出)${NC}"
        $COMPOSE exec "$SERVICE" sh
        ;;
    *)
        cat <<EOF
Enterprise AI Agent 运维工具
当前命名空间：$PREFIX
操作目录：$(pwd)

用法：bash $0 <命令>

命令：
  status            查看所有容器状态
  logs [服务名]     查看实时日志（可指定 backend/postgres/n8n）
  restart           重启所有服务
  stop              停止并移除容器（数据不丢）
  start             启动已存在的服务
  backup            备份 PostgreSQL 数据库到 backups/
  health            调用后端健康检查接口
  diagnose          一键自检（容器/服务可达/端口/防火墙/错误日志），排障先跑这个
    (别名 doctor)
  shell [服务名]    进入容器内部（默认 backend）
EOF
        ;;
esac
