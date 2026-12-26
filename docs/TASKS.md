# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-26｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md)｜地质模型专题：`E:\projects\gis-console-server\docs\02-地质模型与配色贴图契约设计.md`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 1. v1.16 待办：API Key 公开图层默认放行、私有图层按需勾选

- [ ] **`ApiKeysView.vue` 允许仅公开图层保存**
  - 移除 `allLayers = false` 时前端「请至少勾选一个要发布的数据服务或文件夹」的阻断校验，允许 `layerIds` 与 `folderIds` 均为空直接保存（代表仅访问公开图层）。
  - 更新弹窗说明与接入指引文案：用简洁大白话说明「公开图层默认放行，私有图层按需勾选授权」。
- [ ] **`ApiKeyScopeTree.vue` 区分公开与私有图层**
  - 依据 `layer.visibility`：公开图层展示为默认已勾选且禁用（附「公开 · 默认放行」标签，不写入 `layerIds`）；私有图层与文件夹支持按需勾选。
- [ ] **`src/utils/apiKeyScope.ts` 更新有效服务计数**
  - `countEffectiveScopeLayers` 在 `allLayers = false` 时始终计入全部公开图层，并与勾选的私有图层/文件夹子树去重。

## 2. v1.9 待办：资产命名、预切片 ZIP 上传与标准坐标系选择器

- [ ] **全站资产文案规范化**
  - 将前端面向用户的「栅格影像」统一改为「**栅格数据**」、「栅格地形」统一改为「**地形数据**」（`category` 枚举保持 `imagery` / `terrain` 不变）。
  - 排查范围：导航菜单、数据集列表/详情、上传弹窗、图层预览分组标题、工作台概览、任务中心、图层编辑页及提示文案。

- [ ] **栅格数据 / 地形数据支持上传预切片 `.zip` 包**
  - 上传弹窗选择 `imagery` 或 `terrain` 时，文件选择器 `accept` 增加 `.zip`。
  - 提示文案说明：栅格数据支持原始影像或 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片 `.zip`；地形数据支持原始 DEM 或 `layer.json` + `.terrain` / Terrain-RGB `.zip`。
  - 任务列表与详情补齐 `ingest_imagery_tiles`、`ingest_terrain_tiles` 中文标签。

- [ ] **数据工坊「坐标系重投影」改为标准坐标系下拉选择器**
  - `src/types/domain.ts` 新增 `CrsOption`，`GisDataset` 增加 `crsName?: string | null`。
  - 新增 `fetchCrsCatalog(params?: { q?: string; type?: string; group?: string })` 对接 `GET /api/v1/admin/crs`。
  - 重投影主交互改为按 `groupLabel` 分组的**可搜索下拉框**（展示 `name` + `code` + `areaOfUse`/分带提示，推荐项高亮），默认 `EPSG:4490`；保留「高级自定义 SRID」兜底入口（范围 `2000–100000`）。
  - 数据集列表、详情抽屉与重投影源/目标信息优先展示 `crsName`（缺省兜底 `EPSG:${srid}`）。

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

## 4. 上游依赖

- `ingest_imagery_tiles` / `ingest_terrain_tiles` 真实 Worker 执行待 `gis-processor` 完成；预切片栅格瓦片 `/tiles/` 直出分支待 `gis-map-server` 完成。
