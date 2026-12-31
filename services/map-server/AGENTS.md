# AGENTS.md

本文件为在 `gis-map-server` 仓库协作的 AI Agent 提供项目概览、常用命令、核心红线与任务协作规范。

## 项目概览

**GIS Map Server** 是地理信息管理平台的无状态只读出图与空间资源分发面（Serving Plane），基于 **Python 3.12+ / FastAPI + Gunicorn + Mapnik**（本机默认端口 `8082`），提供 XYZ/WMTS 瓦片、WMS 1.3.0 / 1.1.1、只读 WFS 2.0.0 / 1.1.0、MVT、地形（Terrain）、3D Tiles、Three.js 单体模型与重力数据分发。

## 常用命令

```bash
pytest -q                # 运行测试
ruff check .             # 代码静态检查
ruff format --check .    # 代码格式校验
```

## 核心开发红线

- 仅连接只读数据库账号/只读从库，仅允许访问 `gis_core.gis_layers`、`gis_core.gis_datasets` 与 `gis_data.*` 的 `SELECT` 权限，不访问 `public`。
- 严禁读取 `gis-raw` 原始上传桶；Mapnik XML 样式装载须防 XXE/路径穿越，数据库凭据通过 `${PG_READ_*}` 占位符在内存中注入。
- 严禁在代码中硬编码或提交任何口令、密钥或 `.env`。
- **任务完成即本地提交**：每完成一个独立任务（功能、修复或待办项）并通过 `pytest`、`ruff` 等验证后，必须及时执行本地 `git add` 与 `git commit`（提交信息清晰准确，严禁将 `.env`、密钥、日志或临时构建产物纳入提交；除非用户明确要求，仅本地提交不自动 `git push`）。

## 任务与契约文档

- [docs/TASKS.md](docs/TASKS.md) — 当前活跃待办任务（完成后归档至 `docs/archive/YYYY-MM-completed.md`）
- [docs/开发任务与接口契约.md](docs/开发任务与接口契约.md) — 稳定接口与服务契约
