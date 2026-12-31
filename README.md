# GIS 地理信息管理平台（stravium）

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `stravium` 统一 Monorepo |

本仓库为 GIS 地理信息管理平台统一 Monorepo，**物理合仓、逻辑与部署仍严格保持三后端 + 单前端解耦**，统一管理矢量、栅格、地形、三维模型、重力场与地质模型六大空间资产。

## 目录结构

```text
stravium/
├── AGENTS.md                 # 全平台总控规范 + Skill 路由表
├── README.md                 # 项目总览与快速入口
├── docs/                     # 全平台唯一文档真源（总索引见 docs/README.md）
├── deploy/                   # 本机前置基础设施编排（PostGIS / RustFS / Redis / RabbitMQ）
├── scripts/                  # 本机联调与冒烟检查脚本（dev-status.ps1）
├── apps/
│   └── console-web/          # 前端控制台（Vue 3 / TS / Vite / Naive UI / OL / Cesium / Three）
└── services/
    ├── console-server/       # 控制面（Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway）
    ├── map-server/           # 出图与 3D/地形分发面（Python / FastAPI / Gunicorn / Mapnik）
    └── processor/            # 异步计算面（Python / GDAL / uv）
```

## 文档入口

- **文档中心总索引**：[docs/README.md](docs/README.md)
- **平台总体架构**：[docs/architecture/overview.md](docs/architecture/overview.md)
- **接口与专题契约**：[console-web](docs/contracts/console-web.md) · [map-server](docs/contracts/map-server.md) · [processor](docs/contracts/processor.md) · [geology-model](docs/contracts/geology-model.md)
- **领域术语表**：[docs/GLOSSARY.md](docs/GLOSSARY.md)
- **架构决策记录**：[docs/adr/README.md](docs/adr/README.md)
- **活跃待办清单**：[docs/TASKS.md](docs/TASKS.md)

## 子服务文档

- [apps/console-web/README.md](apps/console-web/README.md)（前端控制台 `:5173`）
- [services/console-server/README.md](services/console-server/README.md)（控制面 `:8081`）
- [services/map-server/README.md](services/map-server/README.md)（出图分发面 `:8082`）
- [services/processor/README.md](services/processor/README.md)（异步计算面 `:9090`）

## 本机状态与冒烟检查

```powershell
# 查看前置容器与四服务健康状态
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev-status.ps1

# 追加执行最小契约冒烟检查（失败返回退出码 1）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev-status.ps1 -Smoke
```
