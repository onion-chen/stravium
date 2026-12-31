# services/map-server — AGENTS.md

无状态只读出图与 3D/地形分发面（Python 3.12+ / FastAPI + Gunicorn + Mapnik），本机默认端口 `8082`。全平台规则见根 [../../AGENTS.md](../../AGENTS.md)。

## 常用命令（在本目录执行）

```bash
pytest -q                # 运行测试
ruff check .             # 静态检查
ruff format --check .    # 格式校验
```

## 服务特有红线

- 仅连接只读数据库账号/从库，仅允许访问 `gis_core.gis_layers`、`gis_core.gis_datasets` 与 `gis_data.*` 的 `SELECT` 权限，不访问 `public`。
- 严禁读取 `gis-raw` 原始上传桶；Mapnik XML 样式装载须防 XXE 与路径穿越，数据库凭据通过 `${PG_READ_*}` 占位符在内存中注入。
- 严禁硬编码或提交任何口令、密钥与 `.env`。
