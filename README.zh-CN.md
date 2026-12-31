<p align="center">
  <img src="docs/design/brand/gis-console-mark.svg" alt="Stravium" width="84" />
</p>

<h1 align="center">Stravium</h1>

<p align="center">
  面向矢量、栅格影像、地形、三维模型、重力场与钻孔地质模型的开源解耦 GIS 地理信息管理平台。
</p>

<p align="center">
  <a href="./README.md">English</a> | <strong>简体中文</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-Apache--2.0-blue.svg" alt="License: Apache-2.0" />
  <img src="https://img.shields.io/badge/Java-25-orange.svg" alt="Java 25" />
  <img src="https://img.shields.io/badge/Python-3.12-3776AB.svg" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Vue-3-42b883.svg" alt="Vue 3" />
</p>

---

## 项目概览

**Stravium** 采用单一 Monorepo 组织代码，**物理合仓、逻辑与部署严格保持三后端 + 单前端解耦**：

| 服务 | 目录 | 定位 | 技术栈 | 本机端口 |
|---|---|---|---|---|
| **控制面** | `services/console-server` | 认证、API Key、元数据、样式编译、任务与 Outbox 编排 | Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway | `8081` |
| **出图分发面** | `services/map-server` | 无状态只读 XYZ/WMS/WFS/MVT、地形、3D Tiles、模型、重力场与地质模型分发 | Python 3.12 / FastAPI / Gunicorn / Mapnik | `8082` |
| **异步计算面** | `services/processor` | 异步 GDAL / Python / Node 计算 Worker（无公网 HTTP API） | Python 3.12 / GDAL / Node 24 | `9090`（仅探针） |
| **前端控制台** | `apps/console-web` | 统一管理控制台与三引擎空间预览工作台 | Vue 3 / TypeScript / Vite / Naive UI / OL / Cesium / Three | `5173` |

## 六大空间资产

| `category` | 典型原始格式 | 标准化落点 | 支持发布服务 |
|---|---|---|---|
| `vector` | Shapefile ZIP、GeoJSON、GPKG | PostGIS `gis_data.layer_<id>`（EPSG:4326 + GIST） | `wms_wmts`、`wfs`、`mvt` |
| `imagery` | GeoTIFF、预切片瓦片 ZIP | S3 `gis-cog`（COG 或 XYZ 瓦片） | `wms_wmts` |
| `terrain` | DEM GeoTIFF、预切片地形 ZIP | S3 `gis-terrain`（Quantized-Mesh / Terrain-RGB） | `terrain` |
| `model_3d` | 3D Tiles、glTF/GLB、OBJ、FBX、STL、PLY、OSGB | S3 `gis-models` | `3dtiles`、`three_model` |
| `gravity_field` | NetCDF、GeoTIFF、`.gfc`/`.shc`、CSV/JSON | S3 `gis-cog`（`gravity/<id>/`） | `gravity_field` |
| `geology` | 双表钻孔 ZIP / XLSX / CSV | S3 `gis-models`（`geology/<id>/`） | `geology_model` |

## 总体架构

```mermaid
flowchart TB
  Client["前端控制台 / QGIS / ArcGIS / Cesium"]
  GW["Nginx / APISIX / Ingress"]
  API["console-server :8081"]
  MAP["map-server :8082"]
  PROC["processor :9090"]
  PG[("PostgreSQL 18 + PostGIS 3.7")]
  S3[("RustFS (S3): raw / cog / terrain / models / styles")]
  MQ[("RabbitMQ / PG 轮询")]

  Client --> GW
  GW -->|"/api/v1/**"| API
  GW -->|"/tiles /ogc /mvt /terrain /3dtiles /models /gravity /geology /styles"| MAP
  GW -. "auth_request" .-> API
  API --> PG
  API --> MQ
  API --> S3
  MQ --> PROC
  PROC --> PG
  PROC --> S3
  MAP --> PG
  MAP --> S3
```

## 一键体验（Docker Compose）

通过单一 Nginx 入口 `http://127.0.0.1:8080` 启动全栈体验：

```bash
git clone https://github.com/onion-chen/stravium.git
cd stravium
docker compose -f deploy/docker-compose.yml up --build -d
```

> **提示**：`deploy/docker-compose.yml` 中的默认凭据仅用于本地演示。非本机部署前请务必在 `deploy/.env` 中覆盖所有口令与 `JWT_SECRET`。

## 本机开发

仅启动前置基础设施（PostGIS、RustFS、Redis、RabbitMQ）：

```bash
docker compose -f deploy/docker-compose.dev.yml up -d
```

检查四服务运行状态并执行只读契约冒烟检查（Windows PowerShell）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev-status.ps1 -Smoke
```

子服务文档：[console-web](apps/console-web/README.md) · [console-server](services/console-server/README.md) · [map-server](services/map-server/README.md) · [processor](services/processor/README.md)

## 文档导航

- [文档中心总索引](docs/README.md)
- [平台总体架构](docs/architecture/overview.md)
- [接口与专题契约](docs/contracts/console-web.md)（`console-web`、`map-server`、`processor`、`geology-model`）
- [领域术语表](docs/GLOSSARY.md)
- [架构决策记录（ADR）](docs/adr/README.md)
- [活跃待办清单](docs/TASKS.md)

## 贡献与安全

- 提交 PR 前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)。
- 发现安全漏洞请按 [SECURITY.md](./SECURITY.md) 私下报告，切勿提交公开 Issue。

## 开源协议

基于 [Apache License, Version 2.0](./LICENSE) 发布。
