# GIS 地理信息管理平台（gis-platform）

本仓库为 GIS 地理信息管理平台统一 Monorepo，**物理合仓、逻辑与部署仍严格保持四服务解耦**。

## 目录结构

```text
gis-platform/
├── AGENTS.md                 # 全平台总控规范 + Skill 路由表
├── docs/                     # 全平台唯一文档真源（架构契约、GLOSSARY、ADR、TASKS）
├── deploy/                   # 本机前置基础设施编排（PostGIS / RustFS / Redis / RabbitMQ）
├── scripts/                  # 本机联调辅助脚本（如 dev-status.ps1）
├── apps/
│   └── console-web/          # 前端控制台（Vue 3 / TS / Vite / Naive UI / OL / Cesium / Three）
└── services/
    ├── console-server/       # 控制面（Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway）
    ├── map-server/           # 出图与 3D/地形分发面（Python / FastAPI / Gunicorn / Mapnik）
    └── processor/            # 异步计算面（Python / GDAL / uv）
```

## 快速入口

- 架构与契约真源：[docs/01-架构与契约设计说明书.md](docs/01-架构与契约设计说明书.md)
- 领域术语表：[docs/GLOSSARY.md](docs/GLOSSARY.md)
- 架构决策记录：[docs/adr/README.md](docs/adr/README.md)
- 活跃待办：[docs/TASKS.md](docs/TASKS.md)
- 本机四服务探活：`powershell -ExecutionPolicy Bypass -File scripts/dev-status.ps1`
