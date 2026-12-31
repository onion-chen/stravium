# services/processor — AGENTS.md

异步计算面（Python 3.12+ / GDAL / uv），无公网入口，仅内部 `/healthz`、`/readyz`、`/metrics`（默认端口 `9090`）。全平台规则见根 [../../AGENTS.md](../../AGENTS.md)。

## 常用命令（在本目录执行）

```bash
pytest -q                # 运行测试
ruff check .             # 静态检查
ruff format --check .    # 格式校验
```

## 服务特有红线

- GDAL 与外部工具一律以独立子进程执行，超时强杀并清理临时目录 `work_dir`。
- 严禁将外部 `/vsicurl/`、`/vsis3/`、`/vsizip/` 等虚拟路径直接传递给子进程作为输入源；先安全下载至本地工作目录再处理。
- ZIP 解压严格校验防 Zip Slip（`..`、绝对路径、符号链接）与 Zip Bomb；矢量目标表名只允许由正整数 `dataset_id` 生成 `gis_data.layer_{dataset_id}`。
- 不访问 `public`、`gis_core.gis_outbox`、`gis_core.gis_layers` 或 `gis-styles` 桶；严禁硬编码或提交任何口令、密钥与 `.env`。
