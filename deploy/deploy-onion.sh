#!/usr/bin/env bash
# Onion Code Lab 部署脚本（rootless podman + host 网络）
# 三容器共享宿主 loopback：nginx(8088) / site(3100) / server(8081)，数据库走宿主 127.0.0.1:5432
#
# 前置产物（放在 $ONION_BASE，默认 ~/onion-deploy）：
#   server/app.jar        —— mvn -DskipTests package 产物
#   site/.output/         —— npm run build:site（Nuxt SSR 产物）
#   admin/dist/           —— npm run build:admin（静态站点，base=/admin/）
#   uploads/              —— 上传目录（与 server/nginx 共享）
#   nginx.conf            —— 本仓库 deploy/nginx.conf
#
# 必需环境变量：DB_PASSWORD、JWT_SECRET(>=32 字节)、ADMIN_INIT_PASSWORD
set -euo pipefail

BASE="${ONION_BASE:-$HOME/onion-deploy}"
IMAGE_JDK="${IMAGE_JDK:-docker.1ms.run/library/eclipse-temurin:25-jre}"
IMAGE_NODE="${IMAGE_NODE:-docker.1ms.run/library/node:22-alpine}"
IMAGE_NGINX="${IMAGE_NGINX:-docker.1ms.run/library/nginx:stable-alpine}"

: "${DB_PASSWORD:?请设置 DB_PASSWORD}"
: "${JWT_SECRET:?请设置 JWT_SECRET（>=32 字节）}"
: "${ADMIN_INIT_PASSWORD:?请设置 ADMIN_INIT_PASSWORD}"
ADMIN_INIT_USERNAME="${ADMIN_INIT_USERNAME:-admin}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"
DB_NAME="${DB_NAME:-onion_code_lab}"
DB_USER="${DB_USER:-postgres}"

echo "== 清理旧容器/Pod =="
podman pod rm -f onion >/dev/null 2>&1 || true
for c in onion-nginx onion-site onion-server; do podman rm -f "$c" >/dev/null 2>&1 || true; done

echo "== 启动 server（host 网络 8081）=="
podman run -d --name onion-server --network host \
  -e TZ=Asia/Shanghai \
  -e DB_HOST="$DB_HOST" -e DB_PORT="$DB_PORT" -e DB_NAME="$DB_NAME" \
  -e DB_USER="$DB_USER" -e DB_PASSWORD="$DB_PASSWORD" \
  -e JWT_SECRET="$JWT_SECRET" \
  -e ADMIN_INIT_USERNAME="$ADMIN_INIT_USERNAME" -e ADMIN_INIT_PASSWORD="$ADMIN_INIT_PASSWORD" \
  -e SERVER_PORT=8081 -e UPLOAD_DIR=/data/uploads \
  -v "$BASE/server/app.jar:/app/app.jar:Z" \
  -v "$BASE/uploads:/data/uploads:Z" \
  "$IMAGE_JDK" java -jar /app/app.jar

echo "== 启动 site（host 网络 3100，SSR 直连 127.0.0.1:8081）=="
podman run -d --name onion-site --network host \
  -e TZ=Asia/Shanghai -e PORT=3100 -e NUXT_API_ORIGIN=http://127.0.0.1:8081 \
  -v "$BASE/site/.output:/app/.output:Z" \
  "$IMAGE_NODE" node /app/.output/server/index.mjs

echo "== 启动 nginx（host 网络，listen 8088）=="
podman run -d --name onion-nginx --network host \
  -e TZ=Asia/Shanghai \
  -v "$BASE/nginx.conf:/etc/nginx/conf.d/default.conf:Z" \
  -v "$BASE/admin/dist:/usr/share/nginx/html/admin:Z" \
  -v "$BASE/uploads:/data/uploads:Z" \
  "$IMAGE_NGINX"

echo "== 等待后端就绪 =="
ok=""
for i in $(seq 1 60); do
  if curl -sf http://127.0.0.1:8088/api/v1/ping >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
if [ -n "$ok" ]; then echo "backend ready"; else echo "backend NOT ready"; podman logs onion-server 2>&1 | tail -25; fi

echo "== 健康检查 =="
echo -n "ping: "; curl -s http://127.0.0.1:8088/api/v1/ping; echo
echo -n "posts: "; curl -s "http://127.0.0.1:8088/api/v1/posts?page=1&size=2" | head -c 300; echo
echo -n "site /: "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8088/
echo -n "admin /admin/: "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8088/admin/
echo -n "favicon: "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8088/admin/favicon.svg

echo "== 容器状态 =="
podman ps --format '{{.Names}} | {{.Status}}' | grep onion || true
