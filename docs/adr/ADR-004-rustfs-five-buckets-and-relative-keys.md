# ADR-004：RustFS 五桶职责与相对 Key 安全红线

- **状态**：已采纳（2026-12-31）

## 背景
原始上传包、处理成品、3D 模型与渲染样式具有不同的访问方与安全等级；若混放同一桶并落库绝对路径，既不利于权限隔离，也无法迁移存储后端。

## 决策
使用 5 个职责隔离的桶：`gis-raw`、`gis-cog`、`gis-terrain`、`gis-models`、`gis-styles`（见 `docs/architecture/overview.md`）。数据库仅存相对 Key，严禁落库绝对路径；`ObjectStorageClient` 强制校验禁止 `..` 与 `/vsi`。`map-server` 严禁读取 `gis-raw`，`processor` 严禁访问 `gis-styles`。

## 后果
- 存储迁移只需切换 S3 端点与凭证；
- 有效阻断路径穿越与未授权原始文件暴露。
