# stravium 文档中心

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `stravium` Monorepo 全平台（`apps/console-web`、`services/console-server`、`services/map-server`、`services/processor`） |

本目录为 `stravium`（GIS 地理信息管理平台）唯一文档真源。普通技术文档统一使用**英文小写 kebab-case** 命名，保留业界约定的全大写入口与治理文件（`README.md`、`AGENTS.md`、`GLOSSARY.md`、`TASKS.md`、`ADR-NNN-*.md`）。

## 目录结构

```text
docs/
├── README.md                  # 文档中心总索引与维护规范
├── GLOSSARY.md                # 全平台唯一领域术语表
├── TASKS.md                   # 全平台唯一活跃待办清单（≤ 120 行）
├── architecture/
│   └── overview.md            # 平台总体架构与核心设计真源
├── contracts/
│   ├── console-web.md         # 前端控制台接口契约
│   ├── map-server.md          # 出图与分发面接口契约
│   ├── processor.md           # 异步计算面与数据工坊契约
│   └── geology-model.md       # 地质模型与配色贴图专题契约
├── adr/
│   ├── README.md              # 架构决策记录（ADR）索引
│   └── ADR-001 ~ ADR-006      # 关键架构取舍记录
└── archive/                   # 历史完工记录归档（只读快照）
    ├── console-web/
    ├── map-server/
    └── processor/
```

## 阅读导航

| 角色 / 场景 | 推荐阅读入口 |
|---|---|
| **新成员上手** | 根 [README.md](../README.md) → [平台总体架构](./architecture/overview.md) → [领域术语表](./GLOSSARY.md) |
| **前端 / 控制面联调** | [前端接口契约](./contracts/console-web.md) · [console-web README](../apps/console-web/README.md) · [console-server README](../services/console-server/README.md) |
| **出图 / 3D 分发对接** | [出图分发面契约](./contracts/map-server.md) · [map-server README](../services/map-server/README.md) |
| **异步计算 / 数据工坊** | [计算面契约](./contracts/processor.md) · [processor README](../services/processor/README.md) |
| **地质模型专题** | [地质模型与配色贴图契约](./contracts/geology-model.md) |
| **架构取舍追溯** | [ADR 索引](./adr/README.md) |
| **日常开发待办** | [活跃任务清单](./TASKS.md) |

## 文档维护规范

1. **命名规范**：新增技术文档一律使用英文小写 kebab-case（禁止中文文件名与空格）；架构决策使用 `ADR-NNN-<topic>.md`。
2. **四角色分工**（与根 [AGENTS.md](../AGENTS.md) 一致）：
   - **宪法与规范**：根 `AGENTS.md` + 4 份子服务 `AGENTS.md`。
   - **契约与术语**：`docs/architecture/`、`docs/contracts/`、`docs/GLOSSARY.md`（不写待办流水账）。
   - **架构决策**：`docs/adr/`。
   - **活跃待办**：`docs/TASKS.md`（完成后直接删除，不再堆积历史记录）。
3. **顶部元信息表**：所有现行技术文档统一包含 `文档版本 / 更新日期 / 文档状态 / 适用范围`。
4. **安全与路径红线**：严禁写入明文口令、Access/Secret Key 或 `JWT_SECRET`；文档内跨文件引用一律使用相对路径，禁止出现合仓前的本机绝对路径（如 `E:\projects\gis-*`）。
