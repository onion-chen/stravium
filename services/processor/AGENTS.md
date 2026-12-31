# AGENTS.md

本文件为在 `gis-processor` 仓库协作的 AI Agent 提供项目概览、常用命令、核心红线与任务协作规范。

## 项目概览

**GIS Processor** 是地理信息管理平台的独立异步计算面（Compute Plane），基于 **Python 3.12+ / GDAL**，无公网业务入口（仅内部 `/healthz`、`/readyz`、`/metrics`，默认端口 `9090`），从 `gis.jobs.light` / `gis.jobs.heavy` 队列或 `gis_core.gis_jobs` 表消费任务，处理矢量数据、栅格数据、地形数据、三维模型与重力数据，并将标准化产物写入 PostGIS `gis_data` 与 RustFS 对应桶。

## 常用命令

```bash
pytest -q                # 运行测试
ruff check .             # 代码静态检查
ruff format --check .    # 代码格式校验
```

## 核心开发红线

- GDAL / 外部工具一律以独立子进程执行，超时强杀并清理临时目录 `work_dir`。
- 严禁将外部 `/vsicurl/`、`/vsis3/`、`/vsizip/` 等虚拟路径直接传递给子进程作为输入源；先安全下载至本地工作目录再处理。
- ZIP 解压严格校验防 Zip Slip（`..`、绝对路径、符号链接）与 Zip Bomb；矢量目标表名只允许由正整数 `dataset_id` 生成 `gis_data.layer_{dataset_id}`。
- 不访问 `public`、`gis_core.gis_outbox`、`gis_core.gis_layers` 或 `gis-styles` 桶；严禁在代码中硬编码或提交任何口令、密钥或 `.env`。
- **任务完成即本地提交**：每完成一个独立任务（功能、修复或待办项）并通过 `pytest`、`ruff` 等验证后，必须及时执行本地 `git add` 与 `git commit`（提交信息清晰准确，严禁将 `.env`、密钥、日志或临时构建产物纳入提交；除非用户明确要求，仅本地提交不自动 `git push`）。

## 任务与契约文档

- [docs/TASKS.md](docs/TASKS.md) — 当前活跃待办任务（完成后归档至 `docs/archive/YYYY-MM-completed.md`）
- [docs/开发任务与接口契约.md](docs/开发任务与接口契约.md) — 稳定接口与队列契约
