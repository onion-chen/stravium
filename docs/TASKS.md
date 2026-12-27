# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-27｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md)｜地质模型专题：`E:\projects\gis-console-server\docs\02-地质模型与配色贴图契约设计.md`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 1. v1.10 待办：API Key 服务目录接入说明

- [ ] **API Key 管理页/接入说明补充 `GET /api/v1/open/catalog` 示例**
  - 请求头必填 `X-API-Key`；支持 `mode=tree`（按系统目录树返回，`folders` + `uncategorizedServices`）与 `mode=flat`（仅返回 `services` 平铺列表，方便调用方自行组织）。
  - 支持分页与过滤参数：`page`（默认 `1`）、`size`（默认 `20`，服务端硬上限 `maxSize=50`）、`folderId`、`includeSubfolders`、`serviceType`、`keyword`；响应含 `total`、`hasMore`、`maxSize`。

## 2. v1.9 待办：资产命名与预切片 ZIP 上传

- [ ] **全站资产文案规范化**
  - 将前端面向用户的「栅格影像」统一改为「**栅格数据**」、「栅格地形」统一改为「**地形数据**」（`category` 枚举保持 `imagery` / `terrain` 不变）。
  - 排查范围：导航菜单、数据集列表/详情、上传弹窗、图层预览分组标题、工作台概览、任务中心、图层编辑页及提示文案。

- [ ] **栅格数据 / 地形数据支持上传预切片 `.zip` 包**
  - 上传弹窗选择 `imagery` 或 `terrain` 时，文件选择器 `accept` 增加 `.zip`。
  - 提示文案说明：栅格数据支持原始影像或 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片 `.zip`；地形数据支持原始 DEM 或 `layer.json` + `.terrain` / Terrain-RGB `.zip`。
  - 任务列表与详情补齐 `ingest_imagery_tiles`、`ingest_terrain_tiles` 中文标签。

## 3. v1.8 待办：三引擎兼容矩阵与左侧独立勾选改造

- [ ] **类型与兼容工具层（`src/types/domain.ts`、`src/utils/previewEngine.ts`）**
  - `GisLayer` / `OpenGisLayer` 增加 `supportedEngines?: PreviewEngine[]`。
  - 拆分 `supportedEnginesForServiceType(serviceType)` / `isLayerSupportedByEngine(layer, engine)`（优先读 `layer.supportedEngines`，兜底兼容矩阵）与 `recommendedPreviewEngine(serviceType)`。
  - `countPreviewEngineLayers(layers)` 按兼容矩阵交叉计数（`wms_wmts` / `wfs` 同时计入 OpenLayers 与 Cesium）。

- [ ] **`src/views/LayerPreviewView.vue`（各引擎独立勾选 + 不可用图层沉底折叠）**
  - 将 `layerState[id].visible` 升级为 `visibleByEngine[engine][id]`；跨引擎 OGC 图层互不自动带入。
  - 主列表仅展示当前引擎可用图层；不支持的图层沉底收进「其他引擎图层 (N)」折叠区并提示推荐引擎（支持一键切换并勾选定位），禁用 Three.js 下的 bbox 定位等不可用操作。
  - 「已叠加」计数与「全部显示 / 全部隐藏」仅作用于当前引擎可用图层；向三个 Workbench 传参按兼容矩阵严格过滤。

- [ ] **`src/components/CesiumWorkbench.vue` 新增 OGC 叠加能力**
  - `wms_wmts`：使用 `UrlTemplateImageryProvider` 叠加 `/tiles/{slug}/{z}/{x}/{y}.png?v={styleVersion}`，同步 `alpha = layer.opacity`。
  - `wfs`：复用 `buildWfsFeatureRequest` 拉取 GeoJSON，通过 `Cesium.GeoJsonDataSource.load(..., { clampToGround: true })` 叠加并接入要素属性表弹窗。

- [ ] **`src/views/LayerEditorView.vue` 预览引擎按钮联动**
  - 优先依据 `savedLayer.supportedEngines`（兜底本地兼容矩阵）禁用不支持的引擎按钮并提示原因。

- [ ] **验收标准**
  - `pnpm build` 零错误；验证 OpenLayers / Cesium / Three.js 切换、独立勾选、计数/全选逻辑与 Cesium 叠加 OGC 图层均正常。

## 4. v1.13 待办：数据工坊影像工具收敛与切片增强（2026-12-27）

- [ ] **移除已下线的 3 个影像工具**
  - 从工具新建/选择列表中移除 `toolbox_imagery_mosaic`（影像镶嵌）、`toolbox_imagery_clip`（影像裁剪）、`toolbox_imagery_nodata`（影像去黑边），与 `/api/v1/admin/toolbox/tools` 返回的 **6 组 17 个**工具对齐；历史任务列表/详情保留兜底中文标签。
- [ ] **升级「影像切片」（`toolbox_imagery_tiles`）提交表单**
  - **多栅格选择**：工作目录模式下支持多选栅格文件并通过 `inputPaths` 提交（`supportsMultiInput: true`）。
  - **切片坐标系（`tileSrid`）**：新增下拉/单选，支持 `3857`（Web Mercator，默认）与 `4326`（WGS84 经纬度切片）。
  - **无效背景颜色/去黑边（`nodataColor` + `nodataTolerance`）**：提供颜色选择器与快捷项（不启用 `""` / 黑色 `#000000` 去黑边 / 白色 `#FFFFFF` 去白边 / 自定义 6 位 `#RRGGBB`），以及去黑边容差（整数 `0..50`，默认 `5`）。

## 5. 上游依赖

- `ingest_imagery_tiles` / `ingest_terrain_tiles` 真实 Worker 执行待 `gis-processor` 完成；预切片栅格瓦片 `/tiles/` 直出分支待 `gis-map-server` 完成。
