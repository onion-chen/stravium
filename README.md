# gis-map-server

`gis-map-server` 是 `gis-console-server`（控制面）与 `gis-processor`（计算面）之后的无状态、只读 Serving Plane：基于 **FastAPI + Gunicorn/UvicornWorker + Mapnik**，提供 XYZ/WMTS 栅格瓦片（含预切片影像直出）、WMS 1.3.0 / 1.1.1（含图例）、只读 WFS 2.0.0 / 1.1.0、MVT 矢量瓦片、Terrain（地形 `layer.json`/切片）、3D Tiles、Three.js 模型、重力数据、地质模型与地质贴图只读分发。

它**只负责读取与出图**：不接收控制面写请求、不做登录鉴权。私有图层由前置 Nginx / APISIX / Ingress 通过 `auth_request` 统一鉴权；本服务不保存会话状态，可通过 HPA 横向扩缩容，也可单机部署。

## 主要能力

- `GET /tiles/{slug}/{z}/{x}/{y}.{ext}`：Web Mercator XYZ 瓦片。矢量与普通影像由 Mapnik 渲染 PNG（支持 `{y}@2x.png`）；`category='imagery'` 且 `artifact_key` 以 `tiles/` 开头的预切片影像直接从 `S3_COG_BUCKET` 读取 `{artifact_key}/{z}/{x}/{y}.{ext}`（`png`/`webp`/`jpg`，兼容 `meta_json.tileFormat` 回退），不依赖 `style_key`、不经过 Mapnik。`?v={styleVersion}` 命中当前样式版本时返回一年 `immutable` 缓存头与 `ETag`；无版本时短缓存 60 秒。
- `GET /ogc/wms`：WMS **1.3.0 / 1.1.1** `GetCapabilities`、`GetMap`（多图层叠加、`EPSG:3857`/`EPSG:4326`、透明 PNG）、`GetFeatureInfo`（只读 PostGIS 空间点查，按版本适配 CRS/SRS、BBOX 轴序与 I/J 或 X/Y）与 `GetLegendGraphic`（基础图例 PNG；无样式返回透明 PNG）。
- `GET /ogc/wfs`：WFS **2.0.0 / 1.1.0** `GetCapabilities`、`GetFeature`（`application/geo+json`；2.0.0 支持 `TYPENAMES`/`COUNT`/`STARTINDEX`，1.1.0 支持 `TYPENAME`/`MAXFEATURES`/按 `SRSNAME` 归一化的 `BBOX`）。
- `GET /terrain/{slug}/layer.json` 与 `GET /terrain/{slug}/{path:path}`：从 `gis-terrain` 只读桶流式返回地形 `layer.json`、`.terrain`（gzip 透传 `Content-Encoding: gzip`）、Terrain-RGB PNG/WebP 等切片资源；支持 `?v={styleVersion}`、HEAD、ETag 与版本化缓存头。
- `GET /3dtiles/{path:path}`：从 `gis-models` 只读桶流式返回 `models/{dataset_id}/tileset.json` 及同目录 `.b3dm`/`.glb`/`.gltf`/纹理等切片资源；按 `gis_layers`/`gis_datasets.artifact_key` 目录前缀校验发布归属，未发布/已下线前缀返回 404；支持 `?v={styleVersion}`、HEAD、ETag/If-None-Match→304 与 MIME 白名单映射。
- `GET /mvt/{slug}/{z}/{x}/{y}.pbf`：只读白名单要素表，经 PostGIS 原生 `ST_TileEnvelope` / `ST_AsMVTGeom`（extent=4096、buffer=64）/ `ST_AsMVT` 输出 MVT 瓦片；支持 gzip、ETag/304、空瓦片 204 与 `?v={styleVersion}` 缓存；宽表属性按白名单裁剪（主键优先，最多 32 列）。
- `GET /models/{path:path}`：Three.js 单体模型（`three_model`）及其同目录 `.glb`/`.gltf`/`.obj`/`.mtl`/`.fbx`/`.stl`/`.ply`/`.bin` 与贴图资源；支持 `?v={styleVersion}`、HEAD、ETag、CORS 与单段 HTTP `Range`（206/416）。
- `GET /gravity/{slug}/manifest.json` 与 `GET /gravity/{slug}/frames/{filename}`：从 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）`gravity/{datasetId}/` 分发重力数据清单与帧；帧文件名严格匹配 `^[0-9]{4}\\.(f32|png|json)$`，支持 `?v={styleVersion}`、HEAD、ETag 与 CORS。
- `GET/HEAD /geology/{layerId}/{path:path}`：按数字 `gis_layers.id` 读取已发布 `geology_model` 图层，从 `S3_MODELS_BUCKET` 的 `geology/{datasetId}/{path}` 流式返回 `manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin` 等；支持 `?v={styleVersion}`、HEAD/ETag/304、CORS 与私有图层 `auth_request` 接入（Nginx 示例）。
- `GET/HEAD /styles/geology-textures/{path:path}`：从 `S3_STYLES_BUCKET` 的 `geology-textures/{path}` 流式返回地质贴图（`png`/`webp`/`jpg`/`jpeg`/`svg`），严格扩展名白名单、路径穿越防护、ETag/304、短缓存、CORS 与 SVG 防御性 CSP。
- `GET /healthz`、`GET /readyz`、`GET /metrics`：存活/就绪探针与 Prometheus 指标。
- **多进程安全**：每个 Gunicorn Worker 内部有独立的 `(layer_id, style_version)` Map LRU；Map 的加载、视口变更与渲染在同一把进程内锁下串行执行，规避 Mapnik `Map` 非线程安全问题。
- **安全样式装载**：从 RustFS `gis-styles` 拉取 XML 与相对路径 SVG；拦截 XXE/DTD/外部实体、未授权数据源与外部文件路径；只读 PG 口令通过 `${PG_READ_*}` 占位符在内存中注入，明文不进入样式 XML、日志或本地缓存。
- **按版本自然失效**：控制面更新样式/数据时只递增 `style_version`；新 URL 自然加载新样式并命中新的缓存键，无需重启或跨节点广播。
- **COG 直读**：栅格样式只允许读取当前图层 `artifact_key` 对应的 `/vsis3/{S3_COG_BUCKET}/{artifact_key}`，由 GDAL `/vsis3/` 执行 HTTP Range 读取。
- **桶隔离**：`gis-styles`、`gis-cog`、`gis-terrain`、`gis-models`（另可选写 `gis-tiles` 二级缓存）各司其职；`gis-styles` 额外承载 `geology-textures/` 贴图，`gis-models` 额外承载 `geology/{datasetId}/` 地质模型，`gis-cog` 承载 `tiles/{datasetId}/` 预切片；重力数据默认复用 `gis-cog`（`S3_GRAVITY_BUCKET` 可独立）；无任何代码路径读取 `gis-raw` 原始上传桶。

## 目录结构

```text
gis-map-server/
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── pyproject.toml
├── src/gis_map_server/
│   ├── main.py                 # 应用装配、TraceId/Metrics 中间件、探针、错误映射
│   ├── config.py               # pydantic-settings 全量环境变量
│   ├── logging_setup.py        # structlog JSON 日志与上下文
│   ├── metrics.py              # Prometheus 指标
│   ├── models.py               # 图层/要素/表白名单模型
│   ├── app_state.py            # 依赖容器
│   ├── gunicorn_conf.py        # 多进程与 CFS 配额感知 Worker 数
│   ├── api/{tiles,wms,wfs,terrain,tiles3d,three_models,gravity,geology,geology_textures,mvt,objects,common}.py
│   ├── cache/metadata.py       # memory/Redis 元数据缓存与发布目录
│   ├── db/catalog_repo.py      # 只读 PostGIS SQL
│   ├── render/{projection,style_loader,mapnik_engine}.py
│   └── storage/s3_client.py    # boto3 / RustFS 与 GDAL S3 环境
├── tests/
└── deploy/
    ├── nginx/gis-map-server.conf
    ├── postgres/01-readonly-role.sh
    └── k8s/gis-map-server.yaml
```

运行时每个 Worker 的 Map LRU 与 SVG 本地缓存都是**可丢弃的进程/实例本地状态**：实例消失无需迁移；任意 Worker 均可处理任意请求。

## 本地开发与测试

需要 Python 3.12+。单元测试全部使用内存替身（Fake 目录/仓储/存储/渲染引擎），不需要真实 PostGIS、RustFS、Redis 或 Mapnik Python 绑定。

```bash
python3.12 -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
ruff check src tests
ruff format --check src tests
```

### 关于 Mapnik Python 绑定

`python-mapnik` **不是 PyPI 上的 pip 发行包**，而是系统包：

- 容器/Ubuntu 24.04：`python3-mapnik`（绑定自 `0.0~20200224-7da019cf9`）+ `libmapnik3.1t64`（Mapnik `3.1.0+ds-7ubuntu2`），通过 `python3 -m venv --system-site-packages` 暴露给虚拟环境。
- Windows 本机的 vcpkg 安装的是 **C++ Mapnik 库**（本机为 `x64-windows-static` 4.0.7），不包含 Python 绑定，不能直接被本服务的 `import mapnik` 使用。本机可运行全部单元测试；**真实 PNG 渲染请在 Docker 镜像（或 Linux + `python3-mapnik`）中验证**。
- 本服务只使用 python-mapnik 3.1 已支持的标准 API：`FontEngine.register_fonts(dir, recurse)`、`load_map_from_string(map, xml, strict, base_path)`、`Map.resize/srs/buffer_size/background/zoom_to_box`、`Image(...).tostring("png")`。

## Docker 单机联调

`docker-compose.yml` 编排：**Nginx（proxy_cache）→ gis-map-server → PostGIS + RustFS**。生产环境请把 `PG_READ_HOST/PG_READ_PORT` 指向 **PgBouncer → PostGIS 只读从库**；本地 compose 的 `postgis` 服务仅用于联调，直连 PostgreSQL 5432，并由初始化脚本创建只读角色 `gis_map_ro`（仅在空数据卷首次初始化时执行）。

```bash
cp .env.example .env
# 编辑 .env，至少替换以下占位值：
#   PG_READ_PASSWORD、POSTGRES_ADMIN_PASSWORD、S3_ACCESS_KEY、S3_SECRET_KEY
# （POSTGRES_ADMIN_USER 默认 gis_admin；按需调整 PG_READ_USER/DB）
docker compose up -d --build
docker compose ps
```

首次启动后：

1. 打开 RustFS Console `http://127.0.0.1:9001`（仅绑定回环），使用 `.env` 中的 `S3_ACCESS_KEY` / `S3_SECRET_KEY` 登录，创建五个桶：`gis-styles`、`gis-cog`、`gis-tiles`、`gis-terrain`、`gis-models`；凭据需与 `.env` 一致。**不要**为本服务配置或授权 `gis-raw`。
2. 通过控制面（`gis-console-server`，库 `gis_console`，`V1`–`V4__layer_service_version.sql` 契约）初始化 `gis_core.gis_layers`、`gis_core.gis_datasets`，并在 `gis_data.layer_{dataset_id}` 导入矢量数据；控制面写入的 Mapnik 样式对象 Key 即 `gis_layers.style_key`（`styles/layer_{layerId}_v{version}.xml`），计算面按 `artifact_key` 上传 COG（`gis-cog`）、地形（`gis-terrain`：`terrain/{dataset_id}/layer.json` + 切片）与 3D Tiles（`gis-models`：`models/{dataset_id}/tileset.json` + 切片）。
3. 访问 Nginx：`http://127.0.0.1:8080`（仅绑定回环；对外请调整端口绑定或前置网关）。

```bash
curl -i http://127.0.0.1:8080/healthz
curl -i http://127.0.0.1:8080/readyz
curl -i http://127.0.0.1:8080/metrics
curl -i http://127.0.0.1:8080/tiles/<slug>/0/0/0.png
curl -i "http://127.0.0.1:8080/tiles/<slug>/0/0/0.png?v=<style_version>"
curl -i "http://127.0.0.1:8080/terrain/<terrain-slug>/layer.json?v=<style_version>"
curl -i "http://127.0.0.1:8080/terrain/<terrain-slug>/0/0/0.terrain"
curl -i "http://127.0.0.1:8080/3dtiles/models/<dataset_id>/tileset.json?v=<style_version>"
curl -i "http://127.0.0.1:8080/3dtiles/models/<dataset_id>/0/0/0.b3dm"
curl -i "http://127.0.0.1:8080/geology/<layer_id>/manifest.json?v=<style_version>"
curl -i "http://127.0.0.1:8080/geology/<layer_id>/model.glb?v=<style_version>"
curl -i "http://127.0.0.1:8080/styles/geology-textures/0/1.png"
```

容器内是非 root 用户 UID/GID `10001`；运行时根文件系统只读，`/tmp` 与 `/var/cache/gis-map-server` 为 `tmpfs`。Nginx 缓存卷为 `nginx-cache`。`map-server` 未直接发布到宿主机端口，只有 Nginx 暴露 `127.0.0.1:8080`。

镜像构建默认锁定 `ubuntu:24.04`、`libmapnik3.1t64=3.1.0+ds-7ubuntu2`、`python3-mapnik=1:0.0~20200224-7da019cf9-5build3` 与 `fonts-noto-cjk=1:20230817+repack1-3`。若 Docker Hub 不可达，可通过 `docker build --build-arg BASE_IMAGE=<内网已验证的 Ubuntu 24.04 镜像> -t gis-map-server:1.0.0 .` 使用等价基础镜像；Mapnik 与字体包的版本 pin 保持不变。Compose 中 PostGIS、RustFS、Nginx 的镜像同样使用固定标签，不使用 `latest`。

### 复用已有本地 `gis-dev-*` 服务或控制面 `.env`

若本机已有运行中的 `gis-dev-postgis`、`gis-dev-rustfs`、`gis-dev-redis`（通常由控制面 `gis-console-server` 的本地编排启动），不要再用本仓库的完整 `docker-compose.yml` 启动同名依赖，以免端口冲突：

- `gis-map-server` 只读取 `PG_READ_*` 连接只读数据库；**不会读取控制面的 `DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD`**。复用控制面的 `.env` 时，`S3_ENDPOINT`、`S3_REGION`、`S3_ACCESS_KEY/SECRET_KEY`、`S3_PATH_STYLE`、`S3_TERRAIN_BUCKET`、`S3_MODELS_BUCKET`、`S3_COG_BUCKET`、`S3_STYLES_BUCKET` 可直接复用（`S3_GRAVITY_BUCKET` 默认 `gis-cog`），请在部署环境或同一 `.env` 中另补充 `PG_READ_HOST/PORT/DB/USER/PASSWORD`（指向 PgBouncer/只读账号）以及 `S3_TILES_BUCKET`、`FONT_DIRECTORY`、`STYLE_CACHE_DIR` 等本服务配置。`PG_READ_DB` 默认已对齐为 `gis_console`。为了保证只读边界，不要用控制面的管理员 `DB_*` 账号替代 `PG_READ_*`。
- 本服务读取的契约已对齐 `gis-console-server` 的 `V1`–`V10` 及 v1.9 地质模型/预切片、v1.16 API Key 公开图层默认放行/私有图层按需授权契约：V3 三层 Schema 隔离后，业务元数据位于 `gis_core.gis_layers`（`service_type`、`service_version`、可空 `style_key`、`style_version`、`visibility`、`min_zoom`、`max_zoom`、`enabled`）与 `gis_core.gis_datasets`（`category`、`artifact_key`、`table_name`、`srid`、`bbox`、`center_lng/center_lat/center_alt`、`meta_json`、`status`），空间表位于 `gis_data.layer_{dataset_id}`；`public` 仅保留认证/API Key 表，本服务**不访问 public 业务表**。`service_version`（`wms_wmts` 1.3.0/1.1.1、`wfs` 2.0.0/1.1.0、`terrain` 1.0.0、`3dtiles` 1.0/1.1、`three_model` 1.0、`gravity_field` 1.0、`geology_model` 1.0）决定图层默认协议版本。控制面与管理员数据库账号仍需按最小权限提供只读角色；本服务不读取 `gis-raw`，不需要也不应授予该桶权限。
- 仅启动本服务时，可在 Linux/容器中设置上述环境变量后运行 `gunicorn --config python:gis_map_server.gunicorn_conf gis_map_server.main:app`，按已有服务地址覆盖 `S3_ENDPOINT`、`PG_READ_HOST` 等；Nginx 可单独使用 `deploy/nginx/gis-map-server.conf` 并按需调整 `upstream`。

### 本机常驻开发容器（自动重启）

本机联调直接使用 [docker-compose.local.yml](docker-compose.local.yml)：只启动 `gis-map-server` 一个容器（容器名 `gis-map-server`，映射 `127.0.0.1:8082`，与前端 Vite 代理及控制面约定一致），通过外部网络 `deploy_default` 复用已运行的 `gis-dev-postgis` / `gis-dev-rustfs` / `gis-dev-redis`（服务名 `postgis` / `rustfs` / `redis`）。`.env` 中的 `PG_READ_*`、`S3_*` 由 compose 插值注入容器，容器不挂载 `.env` 文件。

```bash
docker compose -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.local.yml ps
curl -fsS http://127.0.0.1:8082/healthz
curl -fsS http://127.0.0.1:8082/readyz
docker logs -f gis-map-server
```

- **常态化**：`restart: unless-stopped` + `init: true` + 容器 healthcheck；Docker/主机重启后容器自动拉起。根文件系统只读，`/tmp` 与 `/var/cache/gis-map-server` 为 tmpfs。
- **代码变更自动重启**：源码 `./src` 只读 bind mount 到 `/app/src`，容器命令运行 [deploy/local/dev_supervisor.py](deploy/local/dev_supervisor.py)。监督器轮询 `*.py` 的 mtime/size，检测到改动（含新增/删除文件）后优雅停止旧 Gunicorn Master 并拉起新进程；Gunicorn 异常退出按 1s→10s 退避重启，收到 SIGTERM 时转发并等待 Worker 退出。修改 `.env`/依赖/`pyproject.toml` 不属于源码热重启范围，需要 `docker compose -f docker-compose.local.yml up -d --build` 重建容器。
- 本机 Docker Hub 受限时，compose 默认以已缓存的 Ubuntu 24.04 `ghcr.io/osgeo/gdal:ubuntu-small-3.10.2` 作为 `BASE_IMAGE` 构建；可通过 `MAP_SERVER_BASE_IMAGE` 覆盖。Ubuntu apt 源默认指向 `mirrors.ustc.edu.cn`（`MAP_SERVER_APT_MIRROR` 可覆盖；生产 `docker build` 的默认仍为 `archive.ubuntu.com`）；镜像内仍固定安装同一版本的 Mapnik 与字体包。
- 该 compose 不负责创建桶；五个业务桶 `gis-styles`、`gis-cog`、`gis-terrain`、`gis-models`、`gis-tiles` 需在 RustFS 中存在（`gis-raw` 不配置、不读取）。

### 本机四服务端口规划

| 服务 / 容器 | 端口 | 说明 |
|---|---|---|
| `gis-console-server`（控制面 Java） | `8081` | 前端代理 `/api/v1`；内部鉴权 `/internal/auth/check-layer` |
| `gis-map-server`（本服务） | `8082` | 本机联调固定 `PORT=8082` / `GUNICORN_BIND=0.0.0.0:8082`；前端代理 `/tiles`、`/ogc`、`/mvt`、`/terrain`、`/3dtiles`、`/models`、`/gravity`、`/geology`、`/styles/geology-textures` |
| `gis-processor`（GDAL 计算面） | `9090` | 仅内部 `/healthz`、`/readyz`、`/metrics` 探针，无公网业务端口 |
| `gis-console-web`（Vite 开发服务） | `5173` | 代理 `/api/v1` → `127.0.0.1:8081`，地图/WMS/WFS 路径 → `127.0.0.1:8082` |
| `gis-dev-postgis` | `5432` | `gis_console` 库；只读角色连接 `127.0.0.1:5432` |
| `gis-dev-rustfs` | `9000` / `9001` | S3 API / Console；`127.0.0.1:9000` |
| `gis-dev-redis` | `6379` | 元数据缓存；`127.0.0.1:6379` |
| `gis-dev-rabbitmq` | `5672` / `15672` | AMQP / 管理台 |
| `gitea` | `3000` / `2222` | Web / SSH |

完整 `docker-compose.yml` 的 Nginx 单机编排会把 map-server 容器内监听显式覆盖为 `8000`（upstream/healthcheck 不变），仅通过 `127.0.0.1:8080` 对外；本机四个开发服务直接运行时使用上表端口。`.env.example` 已按本机 `8082` 设置 `PORT` 与 `GUNICORN_BIND`。

## 外部系统契约

### PostgreSQL / PostGIS 只读账号

连接 `PG_READ_HOST:PG_READ_PORT`（生产为 PgBouncer，事务级连接池；仓储关闭自动 prepared statement）上的只读数据库：

- 读 `gis_core.gis_layers`：`id, slug, name, dataset_id, service_type, service_version, style_key, style_version, visibility, min_zoom, max_zoom, enabled`；其中 `style_key` 允许为 NULL，`wfs`/`terrain`/`3dtiles`/`three_model`/`gravity_field`/`geology_model` 及预切片 `imagery` 无 Mapnik 样式，仅非预切片 `wms_wmts` 使用并校验该 Key；`service_version` 为 V4 及后续版本的协议标准版本（缺失/非法时按类型回退默认值）。
- 读 `gis_core.gis_datasets`：`id, category（vector|imagery|terrain|model_3d|gravity_field|geology；V7 起 model_3d 统一承载 3dtiles 与 three_model 两类服务）, artifact_key, table_name, srid, bbox, center_lng, center_lat, center_alt, meta_json, status`
- 读 `gis_data.layer_{dataset_id}`（`dataset_id` 为整型；**SQL 中的要素表名永远由整型主键生成**，不信任 `gis_datasets.table_name` 中的自由文本）

只读角色权限示例（生产由 DBA/控制面管理）：

```sql
GRANT CONNECT ON DATABASE gis_console TO gis_map_ro;
GRANT USAGE ON SCHEMA gis_core, gis_data TO gis_map_ro;
GRANT SELECT ON gis_core.gis_layers, gis_core.gis_datasets TO gis_map_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA gis_data TO gis_map_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA gis_data GRANT SELECT ON TABLES TO gis_map_ro;
ALTER ROLE gis_map_ro SET default_transaction_read_only = on;
```

V3 三层 Schema 中 `public` 仅保留认证与 API Key 表；本服务不会读取 `public.gis_layers` / `public.gis_datasets`，也不应被授予 `public` 业务表权限。初始化脚本 [deploy/postgres/01-readonly-role.sh](deploy/postgres/01-readonly-role.sh) 已同步为 `gis_core` 两张元数据表 + `gis_data.*`；若角色先于控制面 V3 迁移创建，需在迁移完成后重跑脚本补授 `gis_core` 两表 `SELECT`。

仓储每次查询都在 `SET TRANSACTION READ ONLY` 事务中执行，并通过事务级 `set_config('statement_timeout', '<ms>', true)` 强制超时（默认 10s）。WFS/GFI 的 `LIMIT`、`OFFSET`、BBOX 数值、经纬度全部是 psycopg 预编译绑定参数；标识符来自 `information_schema` 白名单并用 `sql.Identifier` 引用。

WFS/GetFeatureInfo 的属性对象由 `jsonb_build_object(...)` 按每块最多 40 个键值对（80 实参，低于 PostgreSQL 单函数 100 实参上限）分块构建，再用 `jsonb ||` 合并为同一个 JSONB 对象；因此支持上百列宽表（如 `contries` 图层的 169 个属性列），并继续只输出 `information_schema` 白名单中的非几何属性列。

GetFeatureInfo 空间点查使用 `ST_DWithin` 做点击容差邻域检索，并以 `ST_Distance` 升序返回最近要素（WFS BBOX 仍使用只读 `ST_Intersects` 包络过滤）；两者都沿用 `t.` 白名单几何列与绑定参数，点击坐标点通过 `ST_Transform` 转到图层 SRID。

### RustFS / S3 与样式 XML

- 桶规划：`S3_STYLES_BUCKET=gis-styles`、`S3_COG_BUCKET=gis-cog`、`S3_TERRAIN_BUCKET=gis-terrain`、`S3_MODELS_BUCKET=gis-models` 为只读；`S3_TILES_BUCKET=gis-tiles` 仅在 `TILE_CACHE_BACKEND=s3` 时作为可选二级瓦片缓存读写；重力数据默认复用 `S3_GRAVITY_BUCKET=gis-cog`。**`gis-raw` 原始上传桶不配置、不读取**；支持 `S3_PATH_STYLE=true`。
- Mapnik XML 对象 Key **直接使用数据库 `gis_layers.style_key`**，例如 `styles/layer_{layerId}_v{styleVersion}.xml`；`STYLE_XML_KEY_TEMPLATE` 仅保留兼容，不再参与 Key 计算。SVG 若被引用，相对 Key 为样式 XML 所在目录（如 `styles/symbols/park.svg`），本地缓存目录为 `STYLE_CACHE_DIR/layer_{layerId}/v{styleVersion}/`。
- 进程启动时由 `configure_gdal_s3_environment` 写入下述 GDAL S3 优化环境变量（使用 `setdefault`，显式外部注入的同名变量优先）：
  `AWS_S3_ENDPOINT`（取自 `S3_ENDPOINT` 的 host:port）、`AWS_HTTPS`（按 endpoint 协议）、`AWS_VIRTUAL_HOSTING=FALSE`、`GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`、`CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif,.tiff`，以及 `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`AWS_REGION`。
- 启动时通过 `mapnik.FontEngine.register_fonts(FONT_DIRECTORY, True)` 递归注册系统字体；镜像预装 `fonts-noto-cjk`。

控制面生成的 XML 需要满足以下**安全白名单**（不满足会返回 500 并记录 `style_validation_failed` 日志，不会输出样式内容）：

1. XML 必须是 UTF-8、无命名空间的 `<Map>`；拒绝 `DOCTYPE`/`ENTITY`/非 XML 声明处理指令；lxml 解析器禁用 DTD、外部实体与网络访问；XML 默认上限 5 MiB。
2. `<Datasource>` 仅允许 `postgis` 或 `gdal`：
   - `postgis` 只能用于矢量图层，五个凭据参数必须**精确等于**以下受控占位符文本（不要在占位符前后加空白）：
     `host=${PG_READ_HOST}`、`port=${PG_READ_PORT}`、`dbname=${PG_READ_DB}`、`user=${PG_READ_USER}`、`password=${PG_READ_PASSWORD}`；
     不接受明文主机/账号/口令，也不接受 `database` 等别名凭据参数。
   - `postgis` 的 `table` 只能是 `layer_{dataset_id}`、`gis_data.layer_{dataset_id}`（大小写不敏感），或 `(SELECT * FROM gis_data.layer_{dataset_id}) AS 别名` 形式；`geometry_table` 同样受限。其他 `postgis` 参数可保留（如 `geometry_field`、`srid`、`estimate_extent`）。
    - `gdal` 只能用于栅格（`category=imagery`）图层且必须有 `artifact_key`；`file` 必须精确等于 `/vsis3/{S3_COG_BUCKET}/{artifact_key}`（不支持任意 URL 或其他桶）；参数仅允许 `type,file,band,srid,extent,nodata,bgcolor,layer`。
3. 禁止 `<FileSource>`、`font-directory`、任何 `base` 属性、命名空间、Datasource 之外的 `<Parameter>`。
4. 符号文件属性（`file` 等）只允许**相对样式 XML 所在目录**的 `.svg` 路径；禁止绝对路径、`..`、URL、盘符、`data:`、Mapnik 表达式（`[...]`）、`.png` 等。SVG 会被下载到 `STYLE_CACHE_DIR/layer_{layerId}/v{styleVersion}/`，原子写入，不写入 XML 明文口令。XML 中的相对路径在加载时被规范化为相对路径。
5. SVG 拒绝 DTD/实体、脚本/事件属性、`foreignObject`、外部 `href`/`src`、`@import`、非 `#fragment` 的 CSS/属性 `url(...)`、`javascript:`/`data:` 等主动或外部引用；仅支持内部 `#id` 引用。

示例 Mapnik XML（与 `gis-console-server` 的 `MapnikStyleBuilder` 对齐；`gis_layers.style_key="styles/layer_501_v3.xml"`，`style_version=3`）。可选的相对 SVG `symbols/park.svg` 会从 `styles/symbols/park.svg` 拉取（控制面默认生成的内置矢量样式不含外部 SVG）：

```xml
<?xml version="1.0" encoding="utf-8"?>
<Map srs="+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +wktext +no_defs" buffer-size="64">
  <Style name="parks">
    <Rule>
      <PolygonSymbolizer fill="#8fd18f" fill-opacity="0.8"/>
      <PointSymbolizer/>
      <TextSymbolizer face-name="Noto Sans CJK SC Regular" size="12" fill="#222222">
        <![CDATA[[name]]]>
      </TextSymbolizer>
    </Rule>
  </Style>
  <Layer name="parks" srs="+init=epsg:4326">
    <StyleName>parks</StyleName>
    <Datasource>
      <Parameter name="type">postgis</Parameter>
      <Parameter name="host">${PG_READ_HOST}</Parameter>
      <Parameter name="port">${PG_READ_PORT}</Parameter>
      <Parameter name="dbname">${PG_READ_DB}</Parameter>
      <Parameter name="user">${PG_READ_USER}</Parameter>
      <Parameter name="password">${PG_READ_PASSWORD}</Parameter>
      <Parameter name="table">gis_data.layer_10</Parameter>
      <Parameter name="geometry_field">geom</Parameter>
      <Parameter name="srid">4326</Parameter>
      <Parameter name="extent">116.0,39.0,117.0,40.0</Parameter>
      <Parameter name="estimate_extent">false</Parameter>
    </Datasource>
  </Layer>
</Map>
```

栅格（COG）图层的数据源片段示例：

```xml
<Datasource>
  <Parameter name="type">gdal</Parameter>
  <Parameter name="file">/vsis3/gis-cog/cog/7/dem.tif</Parameter>
  <Parameter name="band">1</Parameter>
  <Parameter name="srid">3857</Parameter>
</Datasource>
```

其中 `cog/7/dem.tif` 必须是该 `gis_datasets` 行的 `artifact_key`，且 `S3_COG_BUCKET=gis-cog`。

## HTTP 接口契约

### 1. 瓦片 `GET /tiles/{slug}/{z}/{x}/{y}.{ext}`（渲染 PNG 与预切片直出）

- 仅服务 `service_type='wms_wmts'` 的已发布图层。普通矢量/影像图层只接受小写 `png`（`webp`/`jpg` 等返回 `400 INVALID_PARAMETER`，`locator='ext'`），PNG 由 Mapnik 渲染并保持下述既有的 `@2x`、透明空瓦片与 S3 二级缓存语义。
- 可选 `?v={styleVersion}`（规范非负十进制整数）。`v` 等于当前 `style_version` 时：
  `Cache-Control: public, max-age=31536000, immutable` + 强 `ETag`；未带 `v`：`Cache-Control: public, max-age=60`（同样带 `ETag`）。`If-None-Match` 匹配时返回 `304`。
- `v` 与当前版本不一致返回 `404 STYLE_VERSION_UNAVAILABLE`（`Cache-Control: no-store`），视为过期 URL，客户端应重新获取图层元数据。带 `v` 时目录缓存会跳过旧版本缓存回源 PG 确认当前版本。
- 渲染分支可选 `@2x`：路径最后一段写 `{y}@2x.png`，输出 **512×512** PNG；地图范围与对应 z 级瓦片完全一致，`buffer_size` 同比放大。其他倍率（如 `@3x`）返回 400。`@2x` 不使用 S3 二级缓存（S3 Key 契约只定义 1x），但仍有正确的 `Cache-Control`/`ETag`。
- `z` 必须为非负整数、不超过 `MAX_TILE_ZOOM`（硬上限 20），且在图层 `[min_zoom, max_zoom]` 内；`x/y` 必须在 `[0, 2^z - 1]` 内。**格式非法**（非数字、`-1`、未知倍率、z 超 `MAX_TILE_ZOOM` 等）返回 `400 INVALID_PARAMETER`；渲染分支**格式合法但不在图层数据范围**（不在图层缩放范围、x/y 越界）返回 **`200 OK` 透明 PNG**（256×256；`@2x` 为 512×512，所有像素 alpha=0），沿用版本化缓存头/ETag/`304` 语义且不触发引擎渲染；不存在或未发布（`enabled=false` 或数据集非 `ready`）的 `slug` 仍返回 `404 LAYER_NOT_FOUND`，过期 `v` 仍返回 `404 STYLE_VERSION_UNAVAILABLE`。
- **预切片影像直出**：当 `layer.category='imagery'` 且 `artifact_key` 以 `tiles/` 开头（`layer.is_pretiled_imagery`）时，不读取 `style_key`、不调用 Mapnik、不读写 `gis-tiles` 二级缓存，直接从 `S3_COG_BUCKET` 流式读取 `{artifact_key}/{z}/{x}/{y}.{ext}`。请求允许小写 `png`/`webp`/`jpg`（其它扩展 400）；`meta_json.tileFormat`（缺失/非法时兼容 `format`；`jpeg` 兼容 `.jpeg`/`.jpg`）是权威主格式，URL 扩展名仅在主格式对象不存在时回退，响应 MIME 以实际命中的对象扩展名为准，绝不信任对象元数据里的 `Content-Type`。预切片图层 `@2x` 返回 400；坐标越界或候选对象全部不存在返回 `404 TILE_NOT_FOUND`；`artifact_key` 非法返回 `404 LAYER_NOT_FOUND`，均不访问对象存储；存储故障返回 503 且不触发回退。透传 S3 `ETag`、支持 `If-None-Match`→304（含 HEAD）、CORS，版本缓存语义与普通瓦片相同；指标在判定预切片后使用 `cache_status='bypass'`。
- 可选二级缓存 `TILE_CACHE_BACKEND=s3`：Key 严格为 `{layerId}/{styleVersion}/{z}/{x}/{y}.png`（`{layerId}` 是 `gis_layers.id`）。命中且 PNG 魔数合法则直接回传；未命中或 S3 对象损坏则渲染并写入；S3 读/写失败 fail-open 到渲染，不使瓦片请求失败。缓存对象不存在时按未命中处理。
- 缓存响应头不受 S3 缓存是否启用影响；无 S3 缓存时 `If-None-Match` 需要重新渲染当前表示来计算 ETag，但返回 304 空正文。
- 指标 `gis_tile_requests_total{endpoint="tiles",cache_status="s3_hit|s3_miss|bypass|none",http_status="..."}` 记录所有进入瓦片路由的请求（含错误）；`gis_render_duration_seconds{endpoint="tiles"}` 只在实际调用引擎渲染时观测。

### 2. WMS 1.3.0 / 1.1.1 `GET /ogc/wms`

参数名大小写不敏感；`SERVICE=WMS`（缺失时兼容，非 WMS 返回 400）；`VERSION` 支持 `1.3.0` 与 `1.1.1`（其它版本 400）；`REQUEST` 为 `GetCapabilities` / `GetMap` / `GetFeatureInfo` / `GetLegendGraphic`（大小写不敏感）。只支持 GET。`GetCapabilities` 未传 `VERSION` 时默认 `1.3.0`；`GetMap`/`GetFeatureInfo` 未传时默认取首个请求图层的 `service_version`（仅支持上述两版本，缺失/非法回退 `1.3.0`）。

- **GetCapabilities**：根据 `enabled=true` 且数据集 `ready` 的图层动态生成与请求 `VERSION` 对应的 Capabilities XML（`application/vnd.ogc.wms_xml`，`Cache-Control: no-store`）：
  - **1.3.0**：`WMS_Capabilities`，含 `Service`、`Capability/Request`（GetCapabilities / GetMap / GetFeatureInfo / GetLegendGraphic 的 DCP/HTTP/Get）、`EX_GeographicBoundingBox`、`CRS`、按 CRS 轴序书写的 `BoundingBox` 与默认 `Style`。
  - **1.1.1**：`WMT_MS_Capabilities`（`version="1.1.1"`），`Service/Name=OGC:WMS`，`Request/DCPType/HTTP/Get/OnlineResource`，`SRS`、`LatLonBoundingBox`（经/纬度语义）与 `BoundingBox SRS=...`（x/y 顺序）。
  - 两版均仅列出可发布图层，`MaxWidth/MaxHeight/LayerLimit` 反映硬限制。
- **GetMap**：
  - `LAYERS`：逗号分隔，多个图层按给出顺序叠加（第一个在最底层），去重保序，最多 `MAX_WMS_LAYERS`（默认 16）；任一不存在/未发布返回 404 `LayerNotDefined`。
  - `CRS` / `SRS` 与 `BBOX`：仅 `EPSG:3857`、`EPSG:4326`。
    - **1.3.0**：读取 `CRS`；`EPSG:4326` 的输入轴序为 `(lat_min, lon_min, lat_max, lon_max)`，例如 `BBOX=20,10,40,30&CRS=EPSG:4326` 表示经度 10..30、纬度 20..40；`EPSG:3857` 为 `(minx,miny,maxx,maxy)`。Capabilities 中 `EPSG:4326` 的 `BoundingBox` 属性按 CRS 轴序（纬度值在 minx/maxx 属性位置）。
    - **1.1.1**：读取 `SRS`（缺失时兼容 `CRS`）；`EPSG:4326` 的输入轴序为 `(lon_min, lat_min, lon_max, lat_max)`；`EPSG:3857` 为 `(minx,miny,maxx,maxy)`。
  - `WIDTH`/`HEIGHT`：严格正整数，受 `[MIN_MAP_DIMENSION, MAX_MAP_WIDTH/MAX_MAP_HEIGHT]` 限制（默认 16..2048）；超限/非法直接 400。
  - `FORMAT` 必须为 `image/png`；`TRANSPARENT` 仅接受 `TRUE`/`FALSE`（缺省 FALSE）；`STYLES` 必须为空/缺省（仅默认样式）。`GetMap` 支持通过 `image/png` 响应，地图 PNG 采用 RGBA 合成；透明模式强制透明背景，非透明模式在白色底上合成，确保不透明。
  - 渲染在单独工作线程中执行，Mapnik 多图层由 Pillow `alpha_composite` 按 `LAYERS` 顺序合成；单层输出尺寸校验必须等于请求尺寸。
- **GetFeatureInfo**：在 GetMap 参数之外要求 `QUERY_LAYERS`（必须是 `LAYERS` 的非空子集）与像素坐标（从 0 开始，必须 `< WIDTH`/`< HEIGHT`）：**1.3.0 读取 `I`/`J`；1.1.1 读取 `X`/`Y`（兼容 `I`/`J`）**。GFI 只做像素→坐标换算、不实际渲染画布，因此 `WIDTH`/`HEIGHT` 使用独立的 `MAX_FEATURE_INFO_DIMENSION`（默认 16384）上限，而**不**受 `GetMap` 的 `MAX_MAP_WIDTH/HEIGHT`（2048）限制（宽屏前端 `2116×1183` 等可直接 200）；低于 `MIN_MAP_DIMENSION`（或配置值）或高于 `MAX_FEATURE_INFO_DIMENSION` 仍返回 400。像素中心换算：
  `x = minx + (col + 0.5) * width / WIDTH`，`y = maxy - (row + 0.5) * height / HEIGHT`（`col/row` 为 I/J 或 X/Y）；`EPSG:3857` 再转换为经纬度。
  `INFO_FORMAT` 缺省/仅支持 `application/json`；`FEATURE_COUNT` 缺省 `GFI_DEFAULT_FEATURE_COUNT`（10），**超过 `MAX_FEATURE_INFO_FEATURES`（默认 50）时夹紧到上限而不报 400**（负数/非整数格式仍 400）。仅矢量图层可查询（栅格返回 400 `LayerNotQueryable`），不存在/未发布返回 404 `LayerNotDefined`。对每个查询图层调用只读 PostGIS `ST_DWithin` 邻近点查，总返回条数不超过 `FEATURE_COUNT`。响应为 GeoJSON `FeatureCollection`（`features` 中每项附 `layer` slug，`properties` 为属性），`numberReturned` 为实际条数；**未命中要素时返回 `200 OK` + `{"type":"FeatureCollection","features":[],"numberReturned":0}`**，不返回 404/500。
  - **跨世界平铺经度容错（仅 GFI）**：小缩放级别多世界副本可见时，EPSG:4326 的 `BBOX` 可超出常规经纬度范围（如 1.3.0 `BBOX=-85.051129,-383.516134,85.051129,383.516134`）。GFI 放宽 EPSG:4326 BBOX 的范围校验（数值有限、数量、非退化/反转仍校验），先按 `BBOX + (I,J / X,Y)` 算出目标 `(lon, lat)`，再将经度环绕归一化为 `((lon + 180) % 360) - 180`；若目标 `lat` 超出 `[-90, 90]`，直接返回 `200 OK` 空 FeatureCollection（不查询数据库、不报错）。EPSG:3857 的 BBOX 仍严格校验；**严格 GetMap 不经过该宽容路径**，越界 BBOX 仍返回 400。
  - **线/点要素点击容差与最近优先**：GFI 不要求点击点精确落在几何上；按请求 `BBOX/WIDTH/HEIGHT` 的每像素地理跨度 × **8 像素** 计算 `tolerance_deg`（EPSG:4326 直接为度数；EPSG:3857 按点击纬度换算地面米后再转为度数），仓储使用 `ST_DWithin(geom, click_point, tolerance)` 邻近查询，并按 `ST_Distance(geom, click_point)` 升序返回最近要素（同距以主键/ctid 稳定排序）。面要素包含点击点时距离为 0，同样优先命中。直接调用仓储未传 `tolerance_deg` 时使用 0.001° 兜底。
- **GetLegendGraphic**：`REQUEST=GetLegendGraphic&LAYER={slug}&FORMAT=image/png`（兼容 `LAYERS` 别名；一次仅允许一个图层，单图层名支持逗号分隔校验）。从图层 `style_key` 对应的样式 XML 读取首个 `fill`/`stroke` 颜色（兼容 Mapnik 属性与 `CssParameter`）绘制色块 + 图层名的 256×64 RGBA 基础图例，返回 `image/png`、`Cache-Control: no-store`；无 `style_key`、样式对象不存在/不可读或无法提取颜色时返回**透明 PNG 200**，不报错。缺 `LAYER`/多图层/未知图层按 WMS 异常 400/404；非 `image/png` 的 `FORMAT` 返回 400 `InvalidFormat`。
- 错误以 `ServiceExceptionReport`（`application/vnd.ogc.se_xml`）返回，HTTP 状态仍为对应 400/404/500/503；`code` 使用 `InvalidParameterValue`、`InvalidFormat`、`InvalidCRS`、`LayerNotDefined`、`LayerNotQueryable`、`OperationNotSupported` 或 `NoApplicableCode`。OGC 与 JSON 错误响应均为 `Cache-Control: no-store`；5xx 响应正文只含通用文案，不暴露底层细节。WMS 响应不设置共享缓存。

### 3. WFS 2.0.0 / 1.1.0 `GET /ogc/wfs`

参数名大小写不敏感；`SERVICE=WFS`；`VERSION` 支持 `2.0.0` 与 `1.1.0`（缺省 `2.0.0`，其它版本 400）；`REQUEST` 为 `GetCapabilities` / `GetFeature`；只支持 GET。未实现 `DescribeFeatureType` 等其他操作（返回 400 `OperationNotSupported` 的 OWS ExceptionReport）。

- **GetCapabilities**：仅列出已发布（enabled + ready）的矢量图层（`category='vector'`）；要素类型 `Name` 为图层 `slug`；输出格式 `application/geo+json`；`WGS84BoundingBox` 来自图层 `bbox`（视为 WGS84 经/纬度，缺失或退化时回退全球）。
  - **2.0.0**：`WFS_Capabilities`（WFS 2.0 / OWS 1.1 命名空间），要素类型声明 `DefaultCRS=urn:ogc:def:crs:EPSG::4326`。
  - **1.1.0**：`WFS_Capabilities`（`http://www.opengis.net/wfs` / OWS 1.0 命名空间，`version="1.1.0"`），要素类型声明 `DefaultSRS=urn:ogc:def:crs:EPSG::4326`。
- **GetFeature**：
  - 要素类型参数：**2.0.0 主用 `TYPENAMES`，1.1.0 主用 `TYPENAME`（单数）**；为兼容控制面 `serviceUrl`（两版均带 `typenames`）也接受另一别名。每次仅支持单个 slug；多个/为空返回 400。不存在或未发布返回 404 `LayerNotDefined`；非矢量返回 400。表名严格取 `gis_data.layer_{dataset_id}`，仅执行只读 SELECT。
  - `BBOX`：`minx,miny,maxx,maxy[,CRS]`（WGS84；可选第 5 项接受 `EPSG:4326`、`CRS:84`；显式 `urn:ogc:def:crs:EPSG::4326` 则按官方纬度/经度轴序解释）。**WFS 1.1.0 若带 `SRSNAME`，即使 BBOX 只有 4 个数值也按其轴序归一化**：`urn:ogc:def:crs:EPSG::4326`（含 6.6 形式）按纬度/经度，`EPSG:4326` / `CRS:84` 按经度/纬度；`SRSNAME` 与 BBOX 第 5 项不支持其他坐标系。经度须在 `[-180,180]`、纬度须在 `[-90,90]`、不得退化或反转（不支持跨 180° 经线）。
  - 数量与分页：**2.0.0 使用 `COUNT`、`STARTINDEX`；1.1.0 使用 `MAXFEATURES`**。缺省数量为 `WFS_DEFAULT_COUNT`（100，服务启动时会夹到不超过上限），范围 `[0, MAX_WFS_FEATURES]`；**超过 `MAX_WFS_FEATURES`（默认 1000）时夹紧到上限而不报 400**（负数/非整数格式仍 400，不会执行 SQL）。`STARTINDEX` 缺省 0；仅接受不超过 PostgreSQL bigint 上限的非负整数。
  - 响应 `application/geo+json`，GeoJSON `FeatureCollection`，`features` 为 RFC 7946 Feature（几何经 `ST_Transform(..., 4326)` 输出为 WGS84 经纬度），`numberReturned` 为返回条数；**未命中要素（含合法 BBOX 无数据、COUNT/MAXFEATURES=0）时返回 `200 OK` + 空 FeatureCollection（`features: []`, `numberReturned: 0`）**。排序按主键（无主键时按 `ctid`），配合 `LIMIT/OFFSET` 分页。
- WFS 错误返回 OWS `ExceptionReport`（`application/xml`），`exceptionCode` 如上，`locator` 指向出错参数；HTTP 状态为 400/404/500/503。

### 4. 地形 `GET /terrain/{slug}/layer.json` 与 `GET /terrain/{slug}/{path:path}`

- 仅服务 `enabled=true`、数据集 `status='ready'` 且 `service_type='terrain'` 的图层；不存在、未发布、未就绪或服务类型不符均返回 `404 LAYER_NOT_FOUND`，不访问对象存储。`layer.json` 支持可选 `?v={styleVersion}`；子资源支持 `.terrain`、Terrain-RGB `.png`/`.webp` 等。
- 对象 Key 固定为 `{artifact_key.rstrip('/')}/{path}`，位于 `S3_TERRAIN_BUCKET`（默认 `gis-terrain`）桶内；`artifact_key` 与请求路径在拼接前严格规范化：拒绝 `..`、前导 `/`、反斜杠、空段/`.` 段、控制字符/NUL、`/vsi` 以及 URL 编码穿越（`%2e%2e`、`%2f`、`%5c`、二次编码等），并校验最终 Key 仍在数据集 artifact 前缀下。
- MIME：`layer.json` 为 `application/json; charset=utf-8`；`.terrain` 为 `application/vnd.quantized-mesh`。`.terrain` 若对象本身是 gzip（魔数 `1f 8b`）或 S3 元数据 `Content-Encoding: gzip`，透传 `Content-Encoding: gzip`；`.png`/`.webp` 为对应图片类型。GET 以流式响应转发，支持 `HEAD`、`ETag` 与准确 `Content-Length`。
- 缓存：`?v=` 合法且等于图层当前 `style_version` 时 `Cache-Control: public, max-age=31536000, immutable`；未带 `v` 或版本不一致时短缓存 `public, max-age=60`（带新 `v` 时缓存目录回源 PG 刷新元数据）。`v` 格式非法返回 400。私有图层由网关 `auth_request` 按 slug 校验，本服务不解析 JWT/API Key。

### 5. 3D Tiles `GET /3dtiles/{path:path}`

- 完整兼容控制面 `GisLayerServiceImpl#buildServiceUrl` 生成的 `{base}/3dtiles/{artifactKey}?v={styleVersion}`（如 `/3dtiles/models/12/tileset.json?v=4`）及同目录切片资源（如 `/3dtiles/models/12/0/0/0.b3dm`）。对象从 `S3_MODELS_BUCKET`（默认 `gis-models`）桶按请求相对路径流式读取；绝不访问 `gis-raw`。
- 路径严格为相对安全 Key；拒绝 `..`、前导 `/`、反斜杠、空段/`.` 段、控制字符以及 URL 编码/二次编码穿越（`%2e%2e`、`%2f`、`%5c` 等）。
- 归属校验：从已发布图层目录（短 TTL 缓存）解析前缀，必须存在 `enabled=true`、数据集 `status='ready'`、`service_type='3dtiles'` 的图层，且其 `artifact_key` 精确等于请求路径（`models/{dataset_id}/tileset.json`）或所在目录前缀（`models/{dataset_id}/`）匹配请求路径；未发布、已下线、其它服务类型或前缀越界（如 `models/12/` vs `models/120/`）一律 404，未授权前不读对象存储。带 `?v=` 且与缓存版本不一致时回源 PG 刷新最新图层元数据后再判定归属。V7 起资产类别统一为 `category='model_3d'`，本路由仅按 `service_type='3dtiles'` 选层，不判断 `category='three_model'`；`category='model_3d'` 的另一图层按各自数据集 `artifact_key` 发布 `service_type='three_model'` 时由 `/models` 分发。
- MIME 映射：`.json` → `application/json; charset=utf-8`；`.glb` → `model/gltf-binary`；`.gltf` → `model/gltf+json`；`.b3dm`/`.i3dm`/`.pnts`/`.cmpt`/`.bin` → `application/octet-stream`；`.png`/`.jpg`/`.jpeg`/`.webp`/`.ktx2` → `image/png`、`image/jpeg`、`image/webp`、`image/ktx2`；其它回退对象 `Content-Type` 或 `application/octet-stream`。
- 缓存与 HEAD：`?v=` 与当前 `style_version` 一致时返回一年 `immutable`；否则（含无 `v` 的 `tileset.json`）返回短缓存 `public, max-age=60`；透传 S3 `ETag`、`Content-Length` 与 `X-Content-Type-Options: nosniff`。支持 `HEAD`（不返回正文）与 `If-None-Match` 匹配时返回无正文 `304`（弱 ETag、逗号列表与 `*` 语义同其他对象端点）。私有 3D Tiles 的网关鉴权说明见 Nginx 配置（URL 不含 slug，需按 `models/{dataset_id}/` 前缀映射图层 slug 或控制面扩展按前缀校验）。
- **CORS（供 Cesium 浏览器直读）**：应用层对所有只读地图资源返回 `Access-Control-Allow-Origin`（默认 `*`，可用 `CORS_ALLOW_ORIGINS` 配置逗号分隔的允许源）、`Access-Control-Expose-Headers`（含 `ETag`、`Content-Encoding`、`Content-Length`、`X-Trace-Id` 等），并处理携带 `Authorization`/`X-API-Key`/`X-Trace-Id`/`If-None-Match` 的 `OPTIONS` 预检（不启用 credentials；私有图层由网关鉴权）。`.glb` 返回 `model/gltf-binary`，`.b3dm` 返回 `application/octet-stream`；`.glb`（3D Tiles 1.1）与 `.b3dm`（3D Tiles 1.0）共用 `models/{targetDatasetId}/` 目录与同一 `/3dtiles/{path}` 路由。

### 6. MVT 矢量瓦片 `GET /mvt/{slug}/{z}/{x}/{y}.pbf`

- `service_type='mvt'`（默认 `service_version='1.0'`，`category='vector'`）的已发布图层；仅查询白名单纯文本要素表 `gis_data.layer_{dataset_id}`，不读取数据库中的自由文本表名。
- SQL：`ST_TileEnvelope(z, x, y)` → `ST_AsMVTGeom(ST_Transform(geom, 3857), bounds.geom, 4096, 64, true)` → `ST_AsMVT(mvt_rows.*, slug, 4096, 'geom', pk)`；列名全部来自 `information_schema` 白名单并用 `sql.Identifier` 引用，z/x/y 绑定参数。
- 属性裁剪：主键优先，然后按表列顺序选取非几何属性列，最多 **32** 列（`MVT_MAX_ATTRIBUTES`）；宽表（如 `contries` 169 个属性列）不会把全部属性写入瓦片，也不会触发 PostgreSQL 参数/函数限制。
- 响应：`Content-Type: application/vnd.mapbox-vector-tile`；支持 `Accept-Encoding: gzip`（`Content-Encoding: gzip` + `Vary: Accept-Encoding`）、强 `ETag` 与 `If-None-Match`→304、`?v={styleVersion}` 命中时一年 `immutable` 否则 60 秒短缓存；空瓦片返回 `204 No Content`（空正文，同样带缓存/ETag）。z 超过 `MAX_TILE_ZOOM`、x/y 越界、负数或非整数返回 400；缺失/非 MVT 图层返回 404。

### 7. Three.js 模型 `GET /models/{path:path}`

- V7 起资产类别统一为 `category='model_3d'`；本路由仅按 `service_type='three_model'`（默认 `service_version='1.0'`）选层，不判断 `category='three_model'`；`category='model_3d'` 的另一图层按各自数据集 `artifact_key` 发布 `service_type='3dtiles'` 时由 `/3dtiles` 分发。数据集 `artifact_key` 指向主模型（如 `three/{datasetId}/model.glb`），其同目录下的材质、`.bin` 与贴图通过同一路径前缀读取；`artifact_key` 为空时回退 `{slug}/model.glb`。
- MIME：`.glb`→`model/gltf-binary`、`.gltf`→`model/gltf+json`、`.obj`→`model/obj`、`.mtl`→`model/mtl`、`.stl`→`model/stl`、`.ply`→`model/ply`、`.fbx`/`.bin`→`application/octet-stream`，`.png/.jpg/.jpeg/.webp/.gif/.bmp/.ktx2/.tga/.dds` 对应图片类型；未知扩展回退对象元数据或 `application/octet-stream`。
- 只从 `gis-models` 桶读取；`reject_encoded_object_path` + `validate_object_subpath` + artifact 目录边界校验，拒绝编码/二次编码穿越、`..`、反斜杠、空段及前缀越界（如 `three/11/` 不会命中 `three/110/`）。
- 支持 `?v={styleVersion}`（匹配一年 immutable，否则 60 秒短缓存）、HEAD、ETag、CORS，以及单段 `Range: bytes=start-end|start-|-suffix`：返回 `206` + `Content-Range`，非法/越界范围返回 `416` + `Content-Range: bytes */total`；所有响应带 `Accept-Ranges: bytes`。多段 Range 暂不支持（按 416 处理）。

### 8. 重力数据 `GET /gravity/{slug}/manifest.json` 与 `frames/{filename}`

- `service_type='gravity_field'`（默认 `service_version='1.0'`）的已发布图层；固定从 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）的 `gravity/{datasetId}/` 前缀读取 `manifest.json` 与 `frames/{filename}`（不信任用户路径/数据库自由文本）。
- 帧文件名严格白名单 `^[0-9]{4}\\.(f32|png|json)$`；不符返回 400；对象不存在返回 404；禁止 URL 编码/二次编码与路径穿越。
- MIME：`.json`→`application/json; charset=utf-8`、`.png`→`image/png`、`.f32`→`application/octet-stream`；支持 HEAD、ETag、CORS 与 `?v={styleVersion}` 缓存（匹配 immutable，否则短缓存）。

### 9. 地质模型 `GET/HEAD /geology/{layerId}/{path:path}`

- `layerId` 为规范正整数 `gis_layers.id`（`^[1-9][0-9]{0,18}$`，不超过 BIGINT 上限），不接受 slug；非法/0/前导零/负数等返回 `400 INVALID_PARAMETER`（`locator='layerId'`），且不访问目录或对象存储。可选 `?v={styleVersion}` 格式非法同样返回 400。
- 只服务 `enabled=true`、数据集 `status='ready'` 且 `service_type='geology_model'` 的图层；缺失、下线、未就绪、ID 不匹配或其它服务类型返回 `404 LAYER_NOT_FOUND`，不读取对象存储。`?v=` 与缓存版本不一致时按 slug 回源刷新，刷新后的图层仍须可发布、服务类型为 `geology_model` 且 ID 相同。
- 对象固定从 `S3_MODELS_BUCKET`（默认 `gis-models`）读取 `geology/{layer.dataset_id}/{path}`；`dataset_id` 必须是正整数，请求路径不参与数据集选择。相对路径先拒绝原始路径中的 `%` 编码（`%2e%2e`、`%2f`、`%5c`、二次编码等），再拒绝 `..`、前导 `/`、反斜杠、空段/`.` 段、控制字符/NUL、`/vsi`（含位于相对路径开头的 `vsi`/`vsis3`），非法返回 400 且不访问存储。
- MIME：`.glb`→`model/gltf-binary`、`.gltf`→`model/gltf+json`、`.json`→`application/json; charset=utf-8`、`.bin`→`application/octet-stream`、常见图片扩展→对应 `image/*`；未知扩展回退对象 `Content-Type` 或 `application/octet-stream`。
- 流式 GET/HEAD，透传 S3 `ETag`、`Content-Length`、`X-Content-Type-Options: nosniff` 与 CORS（暴露 `ETag`）。`?v=` 与当前 `style_version` 一致时一年 `immutable`，无版本或提示与刷新后版本仍不一致时短缓存 60 秒；`If-None-Match`（精确/弱/列表/`*`）匹配返回 `304`（GET/HEAD，空正文，保留 ETag/Cache-Control/CORS）。对象不存在返回 `404 NOT_FOUND`，存储故障返回 `503 UPSTREAM_UNAVAILABLE`；不提供 Range。
- 私有 `geology_model` 图层由网关 `auth_request` 鉴权：URL 直接携带数字 `layerId`，Nginx 示例按 `/geology/{layerId}/...` 捕获并调用控制面 `check-layer?layer={layerId}`；控制面 `check-layer` 已支持数字图层 ID（并应在网关放行不带凭据的 CORS `OPTIONS` 预检）。本服务不解析 JWT/API Key，也不根据 `visibility` 拒绝请求（由网关负责）。

### 10. 地质贴图 `GET/HEAD /styles/geology-textures/{path:path}`

- 固定从 `S3_STYLES_BUCKET`（默认 `gis-styles`）读取 `geology-textures/{path}`，不读取图层目录，不能访问 `styles/layer_*.xml` 等其它对象；原始请求路径只要包含 `%` 即 400，随后严格校验相对路径（`..`、前导 `/`、反斜杠、空段/`.` 段、控制字符/NUL、`/vsi`）。旧式 `geology-textures/../../styles/...` 与编码/二次编码穿越均在访问存储前被拒绝。
- 严格扩展名白名单：`.png`/`.webp`/`.jpg`/`.jpeg`/`.svg`（大小写不敏感）；缺失或其它扩展（`.gif`/`.txt`/`.html`/无扩展等）返回 `400 INVALID_PARAMETER`（`locator='path'`），即使对象存在也不分发。MIME 由白名单扩展名精确确定（`image/png`、`image/webp`、`image/jpeg`、`image/svg+xml`），不信任 S3 对象 `Content-Type`。
- 流式 GET/HEAD，透传 S3 `ETag`、`Content-Length`、nosniff 与 CORS；`If-None-Match`（精确/弱/列表/`*`）匹配返回 `304`。`?v=` 仅做规范整数格式校验与 URL 维度缓存隔离（非法 400）；贴图可能在同一 Key 覆盖更新且无图层版本可校验，故带/不带 `v` 均使用短缓存 `public, max-age=60`，不签发 `immutable`，依赖 ETag 再验证。SVG 响应额外附带 `Content-Security-Policy: default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox`。
- 对象不存在返回 `404 NOT_FOUND`，存储故障返回 503；该路由默认公开只读、不启用图层 `auth_request`。

### 11. 探针、指标与日志

- `GET /healthz`：进程存活即 200，`{"status":"ok","service":"gis-map-server","version":"1.0.0"}`；不访问外部依赖。
- `GET /readyz`：并发检查只读 DB `SELECT 1`、样式桶 `head_bucket`、Mapnik 绑定可导入；全部通过 200，`checks` 各项 `ok`；任一失败 503 `{"status":"not_ready","checks":...}`，不暴露异常细节。超时由 `READINESS_TIMEOUT_S` 控制。K8s startup/liveness 使用 `/healthz`，readiness 使用 `/readyz`。
- `GET /metrics`：Prometheus 文本。要求的核心指标：
  - `gis_tile_requests_total{endpoint, cache_status, http_status}`
  - `gis_render_duration_seconds{endpoint}`（实际渲染耗时，endpoint 为 `tiles` 或 `wms`）
  - `gis_map_cache_entries`、`gis_map_cache_hits_total`、`gis_map_cache_misses_total`
  - 额外：`gis_http_requests_total{method,http_status}`、`gis_http_request_duration_seconds{method}`
  多 Worker 时须设置可写的 `PROMETHEUS_MULTIPROC_DIR`（容器/compose 已设置；Gunicorn Master 启动前会清理该目录中的旧指标文件），`/metrics` 用 `MultiProcessCollector` 聚合全部 Worker。`gis_map_cache_entries` 使用 `livesum` 模式。不要把 `/metrics` 暴露到公网。
- **TraceId**：读取 `X-Trace-Id`，必须匹配 `^[A-Za-z0-9._-]{1,64}$`；非法或缺失生成 UUID，并在所有响应（包括错误及未预期异常兜底）回填 `X-Trace-Id`。structlog JSON 日志（stdout）的每条应用日志自动带 `traceId`、`layer`、`endpoint`；访问日志事件为 `http_request`（方法、路径、状态码、耗时 ms）。OGC 错误不改变异常报文结构，TraceId 在响应头提供；JSON 错误体同时含 `traceId`。

## 部署参考

### Nginx 单机缓存片段

完整配置见 [deploy/nginx/gis-map-server.conf](deploy/nginx/gis-map-server.conf)（`proxy_cache_path`、`upstream`、`server` 均位于 `conf.d/*.conf` 的 `http {}` 上下文）。要点如下：

```nginx
map $http_x_trace_id $gis_trace_id {
    ""      $request_id;
    default $http_x_trace_id;
}
proxy_cache_path /var/cache/nginx/gis_tiles levels=1:2 keys_zone=gis_tiles:100m
                 max_size=20g inactive=7d use_temp_path=off;
proxy_cache_path /var/cache/nginx/gis_objects levels=1:2 keys_zone=gis_objects:64m
                 max_size=10g inactive=7d use_temp_path=off;
upstream gis_map_upstream { server map-server:8000; keepalive 32; }

server {
    listen 80;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Trace-Id $gis_trace_id;

    location ~ ^/tiles/(?<gis_tiles_slug>[^/]+)/[0-9]+/[0-9]+/[0-9]+(@2x)?\.png$ {
        # auth_request /_auth;   # 接入控制面/网关后启用
        proxy_pass http://gis_map_upstream;
        proxy_cache gis_tiles;
        proxy_cache_key "$scheme$proxy_host$uri$is_args$args";
        proxy_cache_lock on;
        proxy_cache_use_stale error timeout updating http_500 http_502 http_503 http_504;
        add_header X-Cache-Status $upstream_cache_status always;
    }
    location /terrain/ {
        proxy_pass http://gis_map_upstream;
        proxy_cache gis_objects;
        proxy_cache_key "$scheme$proxy_host$uri$is_args$args";
        add_header Access-Control-Expose-Headers "ETag, Content-Encoding, Content-Length, X-Cache-Status" always;
    }
    location ~ ^/3dtiles/.*\.(?:b3dm|glb|i3dm|pnts|cmpt|bin|gltf)$ {
        # 大体积二进制流式透传，不进入共享缓存；?v 原样转发
        proxy_pass http://gis_map_upstream;
        proxy_buffering off;
        proxy_request_buffering off;
        add_header Access-Control-Expose-Headers "ETag, Content-Encoding, Content-Length" always;
    }
    location /3dtiles/ {
        proxy_pass http://gis_map_upstream;
        proxy_cache gis_objects;
        proxy_cache_key "$scheme$proxy_host$uri$is_args$args";
        add_header Access-Control-Expose-Headers "ETag, Content-Encoding, Content-Length, X-Cache-Status" always;
    }
    location / {
        proxy_pass http://gis_map_upstream;
        proxy_no_cache 1;
        proxy_cache_bypass 1;
    }
}
```

Nginx 按上游 `Cache-Control` 决定新鲜度：`?v=` 匹配时一年不可变、无版本时 60 秒；错误响应 `no-store` 不缓存；OGC 与 `/metrics` 显式绕过缓存。`/metrics` 建议只允许内网网段访问。`/terrain/`、`/3dtiles/`、`/geology/` 与 `/styles/geology-textures/` 小对象缓存 Key 必须保留 `$is_args$args`（版本化 `?v=` 互不污染）；大体积 `.b3dm`/`.glb`/`.gltf`/`.bin` 等使用独立 regex location 关闭 `proxy_buffering`/`proxy_request_buffering` 并流式透传，不进入共享缓存。完整配置还包含调用控制面 `GET /internal/auth/check-layer?layer={slug}` 的 `auth_request /_auth` 示例：在子请求中转发 `Authorization` 与 `X-API-Key`，通过 `auth_request_set $gis_tenant_id $upstream_http_x_tenant_id` 捕获 `X-Tenant-Id` 后同时透传给上游与客户端；3D Tiles 需按 `models/{dataset_id}/` 前缀映射图层 slug，或由控制面扩展按前缀校验；`/geology/{layerId}/...` 直接把数字 `layerId` 作为 `layer` 传给 `check-layer`，控制面 `check-layer` 已支持数字 `gis_layers.id`。启用 `auth_request` 时，浏览器 CORS 预检 `OPTIONS` 不带凭据，应由网关显式放行（或由内网策略处理），否则会被 401/403 拒绝。v1.16 API Key 拒绝语义：`X-API-Key` 无效、过期或已吊销返回 `401`，有效同租户密钥访问公开图层默认返回 `200`（无需绑定，绑定列表为空亦然），密钥有效但未授权目标私有图层或跨租户返回 `403`，匿名访问公开图层或携带有效 Bearer JWT 返回 `200`，图层不存在或未启用返回 `404`；`auth_request` 对子请求的 `401`/`403` 原样返回客户端，不得以 `error_page 401/403` 或 `proxy_intercept_errors on` 改写，`gis-map-server` 不解析凭据也不产生或改写 `401`/`403`（真实 Nginx 1.26.2 联调矩阵见归档）。注意 `401`/`403` 响应体为 Nginx 默认错误页且不带上游 CORS 头，浏览器端如需读取状态码需在网关补充 `Access-Control-Allow-Origin`；子请求的其他非 2xx 状态（如图层不存在 `404`）会被 Nginx 记为 `500`。上述鉴权示例默认注释，避免本地联调控制面不在线时 Nginx 启动失败。变更缓存目录权限/磁盘容量后执行 `nginx -t && nginx -s reload`。

### Kubernetes 与 HPA 示例

完整清单见 [deploy/k8s/gis-map-server.yaml](deploy/k8s/gis-map-server.yaml)：Deployment（2 副本起、滚动更新 `maxUnavailable: 0`、非 root UID/GID 10001、只读根文件系统、`emptyDir` 放 `/tmp` 与样式缓存、startup/liveness/readiness 探针）、ClusterIP Service、HPA v2 与 PodDisruptionBudget。先创建 Secret（非敏感配置按实际环境名调整）：

```bash
kubectl create secret generic gis-map-server-secrets \
  --from-literal=PG_READ_PASSWORD='***' \
  --from-literal=S3_ACCESS_KEY='***' \
  --from-literal=S3_SECRET_KEY='***' \
  --from-literal=REDIS_URL='redis://:***@redis.gis.svc.cluster.local:6379/0'
kubectl apply -f deploy/k8s/gis-map-server.yaml
```

HPA 片段（CPU 利用率 60% 目标；需安装 `metrics-server`，并按真实出图负载压测后调整 requests/limits 与 HPA 指标）：

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: gis-map-server
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: gis-map-server
  minReplicas: 2
  maxReplicas: 10
  behavior:
    scaleUp:
      stabilizationWindowSeconds: 30
    scaleDown:
      stabilizationWindowSeconds: 300
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 60
```

**Worker 数与 HPA**：`GUNICORN_WORKERS` 未显式设置时，`gunicorn_conf.py` 取 `min(CPU 亲和性核数, cgroup v2 cpu.max / cgroup v1 CFS 配额, os.cpu_count())`，向上取整配额，最少 1。K8s 中仍建议按 CPU/内存 limits 显式设置 `GUNICORN_WORKERS`（示例为 2），让 HPA 通过增加 Pod 副本横向扩展，而不是在单个 Pod 内过度并发占用内存。每个 Worker 独立持有 Map LRU（`MAP_CACHE_SIZE` × 样式/字体开销）；内存不足时优先降低 `MAP_CACHE_SIZE`/Worker 数或增加 Pod 副本。

### 关键环境变量

全量模板见 [.env.example](.env.example)，与 `Settings` 字段一一对应，并包含 Gunicorn/Prometheus 部署变量。常用分组：

| 分组 | 变量 |
|---|---|
| 只读库 | `PG_READ_HOST/PORT/DB/USER/PASSWORD/SSLMODE`、连接池与 `PG_READ_STATEMENT_TIMEOUT_MS`、`TABLE_SCHEMA_CACHE_TTL_S` |
| 对象存储 | `S3_ENDPOINT`、`S3_REGION`、`S3_ACCESS_KEY/SECRET_KEY`、`S3_PATH_STYLE`、`S3_STYLES_BUCKET/S3_COG_BUCKET/S3_TILES_BUCKET/S3_TERRAIN_BUCKET/S3_MODELS_BUCKET/S3_GRAVITY_BUCKET`、`TILE_CACHE_BACKEND=none|s3` |
| 元数据缓存 | `METADATA_CACHE_BACKEND=memory|redis`、`METADATA_CACHE_TTL_S`、`REDIS_URL`、`REDIS_KEY_PREFIX`、超时 |
| 渲染 | `MAP_CACHE_SIZE`、`TILE_BUFFER_SIZE`、`STYLE_CACHE_DIR`、`STYLE_XML_MAX_BYTES`、`STYLE_SVG_MAX_BYTES`、`STYLE_MAX_SVG_ASSETS`、`FONT_DIRECTORY`（`STYLE_XML_KEY_TEMPLATE` 仅兼容保留，已不参与样式 Key） |
| OGC 限额 | `MAX_MAP_WIDTH/HEIGHT=2048`（仅 GetMap 渲染）、`MIN_MAP_DIMENSION=16`、`MAX_FEATURE_INFO_DIMENSION=16384`（GetFeatureInfo 逻辑画布）、`MAX_WMS_LAYERS=16`、`MAX_TILE_ZOOM=20`、`MAX_WFS_FEATURES=1000`、`WFS_DEFAULT_COUNT=100`、`MAX_FEATURE_INFO_FEATURES=50`、`GFI_DEFAULT_FEATURE_COUNT=10` |
| 可观测/部署 | `LOG_LEVEL`、`LOG_ACCESS`、`PUBLIC_BASE_URL`、`ROOT_PATH`、`CORS_ALLOW_ORIGINS`、`READINESS_TIMEOUT_S`、`PORT`、`GUNICORN_*`、`PROMETHEUS_MULTIPROC_DIR` |

元数据缓存切换为 Redis 时，Redis 连接/协议失败会自动降级回源 PG（fail-open），不影响出图正确性；带 `?v=` 的新版本请求在本地缓存版本不一致时会回源 PG 拿到最新 `style_version`，把版本传播延迟限制在无版本请求的 `METADATA_CACHE_TTL_S`（默认 30s）内。

## 验证范围与已知约束

- 已包含并可离线运行的测试覆盖：投影与 WMS 1.3.0/1.1.1 轴序、XYZ 网格；V4 `service_version` 映射/默认回退/旧缓存兼容；对齐 `gis_console` 的目录字段/可空 `style_key`/兼容旧缓存；直接按 `gis_layers.style_key` 加载与非法 Key 拦截、控制面 XML 样例；样式占位符/XXE/路径/数据源白名单与 `artifact_key` GDAL 校验；SVG 安全与本地缓存；Mapnik 引擎注入替身的 LRU/`style_version`/背景恢复/错误脱敏；Tiles/WMS/WFS 双版本参数与响应（1.3.0/1.1.1、2.0.0/1.1.0）；预切片影像 `png`/`webp`/`jpg` 直出、`tileFormat` 主格式与回退、ETag/304/HEAD、版本缓存、路径与 artifact 安全、指标；地形 `layer.json`/`.terrain` gzip/PNG/WebP/HEAD/版本缓存/前缀隔离与穿越防护；3D Tiles `tileset.json`/`.b3dm`/`.glb`/纹理 MIME、前缀归属与下线 404、编码穿越拒绝、版本刷新、HEAD/ETag/304；地质模型 `manifest`/`boreholes`/`glb`/`bin` MIME、数字 layerId 与 datasetId 隔离、版本刷新、304/HEAD/CORS、穿越防护与 Nginx 配置；地质贴图扩展名白名单、路径/前缀隔离、ETag/304/HEAD/CORS、SVG CSP；GetMap 尺寸与 WFS/GFI 要素数上限；Nginx 网关 `auth_request` 凭据转发与 401/403 不重写静态约束；TraceId 与日志上下文；S3 客户端相对 Key 校验与只读流、只读 Repository SQL 构造、内存/Redis 元数据缓存、Gunicorn 配额换算。
- 真实 `python-mapnik` 出图、真实 PostGIS/RustFS/Redis 与容器镜像构建属于部署环境验证；本机无 `python3-mapnik` 时只能验证 Mock 路由层。首次在目标环境启动后，请至少用真实矢量/栅格样式各请求一张瓦片、一次 WMS GetMap、一次 WFS GetFeature，并检查 `/readyz` 与 `/metrics`。
- 当前约束：WMS 仅支持 `image/png` 与默认样式；WFS 每次仅支持单个要素类型（`TYPENAMES` / `TYPENAME`），不实现 `DescribeFeatureType`；本服务只实现 WMS 1.3.0/1.1.1 与 WFS 2.0.0/1.1.0 的 KVP GET 子集，不实现 SOAP/XML 请求体与 WMS SLD；外部符号只支持相对 `.svg`（不支持样式引用 `.png` 图标）；`@2x` 仅用于渲染 PNG、不写入 S3 二级缓存，预切片图层不支持 `@2x`；`gis_layers.visibility` 不参与本服务的访问控制（由前置网关 `auth_request` 根据控制面策略判定），服务仅按 `enabled` 与数据集 `status='ready'` 发布；`gis_datasets.bbox` 按 WGS84 经纬度解释。WMS/WFS 自身响应均为 `no-store`。Terrain/3D Tiles 仅做路径与发布归属校验，不做 3D Tiles 内容解析或瓦片重打包；3D Tiles 私有鉴权依赖网关按 artifact 前缀映射图层 slug 后调用 `check-layer`（或控制面后续扩展前缀校验）；地质模型私有鉴权由网关按数字 `layerId` 调用 `check-layer`（控制面 `check-layer` 已支持数字 `gis_layers.id`）。`STYLE_XML_KEY_TEMPLATE` 已弃用，仅保留配置兼容。
- 日志安全：启动日志只输出脱敏配置摘要；5xx 对客户端统一返回通用文案；Mapnik 异常日志会对 PG 口令与 S3 密钥做替换脱敏，不输出样式 XML 或请求 SQL 参数。

## 许可证

项目元数据声明 Apache-2.0；系统软件包（Mapnik、Noto 字体等）遵循各自发行许可。
