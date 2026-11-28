# 部署（rootless podman + host 网络）

```
浏览器 :8088 ──► nginx
                 ├─ /       → site  (Nuxt SSR, 127.0.0.1:3100)
                 ├─ /api/   → server (Spring Boot, 127.0.0.1:8081)
                 ├─ /admin  → admin 静态（/usr/share/nginx/html/admin）
                 └─ /uploads→ 上传目录卷
server ──► PostgreSQL 127.0.0.1:5432（外部实例，库 onion_code_lab）
```

> 3000 端口常被 gitea 占用，故 site 用 3100；对外统一 8088。

## 1. 构建产物（开发机）
- 后端：`mvn -DskipTests package` → `target/onion-code-lab-server-0.0.1-SNAPSHOT.jar`
- 前台：`npm run build:site` → `web/site/.output`
- 后台：`npm run build:admin` → `web/admin/dist`（base=`/admin/`）

## 2. 上传到 VM
```bash
ssh <vm> 'mkdir -p ~/onion-deploy/{server,site,admin,uploads}'
scp target/*.jar            <vm>:onion-deploy/server/app.jar
scp -r web/site/.output     <vm>:onion-deploy/site/
scp -r web/admin/dist       <vm>:onion-deploy/admin/
scp deploy/nginx.conf       <vm>:onion-deploy/nginx.conf
scp deploy/deploy-onion.sh  <vm>:deploy-onion.sh
scp deploy/registries.conf  <vm>:.config/containers/registries.conf   # 国内镜像加速（按需）
```

## 3. 环境变量（不入库）
```bash
cp deploy/.env.example deploy/.env   # 填 DB_PASSWORD / JWT_SECRET(>=32字节) / ADMIN_INIT_PASSWORD
set -a; . deploy/.env; set +a
```

## 4. 防火墙
```bash
sudo firewall-cmd --add-port=8088/tcp --permanent && sudo firewall-cmd --reload
```

## 5. 运行与验证
```bash
bash deploy-onion.sh
curl -s http://127.0.0.1:8088/api/v1/ping
```

## 访问
- 前台：`http://<vm-ip>:8088/`
- 后台：`http://<vm-ip>:8088/admin/`（账号见 `ADMIN_INIT_USERNAME/PASSWORD`）
- API：`http://<vm-ip>:8088/api/v1/`

## 国内镜像与 IPv4
- 镜像默认走国内源（见 `registries.conf`）。
- 若 VM 无 IPv6 路由，podman 可能因镜像源域名解析到 AAAA 而失败：执行 `SUDO_PW=... bash fix-ipv4.sh`，或临时在 `/etc/hosts` 固定镜像源 IPv4，拉完镜像可删除该固定。

## 回滚
- 镜像/容器级：`podman rm -f onion-nginx onion-site onion-server` 后重新 `bash deploy-onion.sh`。
- 数据：数据库为外部实例，回滚代码不影响数据；迁移遵循只增不改。
