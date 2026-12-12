# ============================================================
# 前端生产镜像：多阶段构建
#   阶段 1  node:22-alpine 编译 Vite 静态资源
#   阶段 2  nginx:alpine   托管静态资源 + 反代 /api 到后端容器
# 容器内统一走服务名 backend:8000 访问后端，与宿主机映射端口无关。
# ============================================================

# ---------- 阶段 1：构建 ----------
FROM node:22-alpine AS builder

WORKDIR /app
COPY package.json package-lock.json ./
# 国内网络直连 registry.npmjs.org 常超时；默认走 npmmirror，可用 build arg 覆盖。
# npm 10 会自动把 lock 文件里 registry.npmjs.org 的 resolved 地址替换为这里的 registry。
ARG NPM_REGISTRY=https://registry.npmmirror.com
RUN npm config set registry ${NPM_REGISTRY} \
    && npm ci --no-audit --no-fund
COPY . .
ARG VITE_API_TARGET=http://backend:8000
ENV VITE_API_TARGET=$VITE_API_TARGET
RUN npm run build

# ---------- 阶段 2：运行 ----------
FROM nginx:1.27-alpine

# 用自定义配置覆盖默认 nginx 配置（静态托管 + /api 反代）
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=15s --timeout=3s --retries=5 --start-period=10s \
    CMD wget -qO- http://127.0.0.1/ >/dev/null 2>&1 || exit 1

CMD ["nginx", "-g", "daemon off;"]
