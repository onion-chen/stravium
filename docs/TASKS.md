# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-22（v1.9）｜控制面基线：`gis-console-server`（`V1`–`V7` + `GET /api/v1/admin/overview` + `GET /api/v1/admin/crs` + 预切片 ZIP 分流 + `GisDatasetView.crsName` + 图层 VO `supportedEngines`）  
> **规则**：本文件只保留当前未完成任务（复选框待勾选形式，目标 ≤ 120 行）。已完成任务验收后移入 `docs/archive/YYYY-MM-completed.md`。稳定接口/端口/错误码见 [前端开发任务与接口契约.md](./前端开发任务与接口契约.md)。

## 1. 当前待办（v1.9 资产命名、预切片 ZIP 上传与标准坐标系选择器）

- [ ] **全站资产文案规范化**
  - 将前端所有面向用户的「栅格影像」统一改为「**栅格数据**」、「栅格地形」统一改为「**地形数据**」（`category` 枚举仍保持 `imagery` / `terrain` 不变）。
  - 排查范围：导航菜单、数据集列表/详情、上传弹窗、`/explore` 图层分组标题、工作台概览、任务中心、图层编辑页及提示文案。

- [ ] **栅格数据 / 地形数据支持上传预切片 `.zip` 包**
  - 上传弹窗选择 `imagery` 或 `terrain` 时，文件选择器 `accept` 增加 `.zip`。
  - 上传提示文案明确说明：「栅格数据支持原始 GeoTIFF/影像或已切好的瓦片目录 `.zip`（`{z}/{x}/{y}.{png|webp|jpg}`）；地形数据支持原始 DEM/GeoTIFF 或已切好的地形瓦片 `.zip`（`layer.json` + `.terrain` 或 Terrain-RGB）」。
  - 控制面已按 `.zip` 后缀自动分流至 `ingest_imagery_tiles` / `ingest_terrain_tiles`；任务列表与详情补齐对应算子中文标签。

- [ ] **数据工坊「坐标系重投影」改为标准坐标系下拉选择器**
  - `src/types/domain.ts` 新增 `CrsOption` 接口，`GisDataset` 增加可选字段 `crsName?: string | null`。
  - 新增 API 调用 `fetchCrsCatalog(params?: { q?: string; type?: string; group?: string })` 对接 `GET /api/v1/admin/crs`。
  - 将数据工坊「坐标系重投影」主交互从裸 `targetSrid` 数字输入框替换为**可搜索分组下拉框**（按 `groupLabel` 分组，选项展示 `name` + `code` + `areaOfUse`/分带提示，推荐项可置顶高亮），默认选中 `EPSG:4490`（CGCS2000 国家大地坐标系）。
  - 保留「高级自定义 SRID」折叠/切换兜底入口（用于目录未收录的冷门 EPSG 编码，范围 `2000–100000`）；提交参数仍保持 `targetSrid`（整数）。
  - 数据集列表、详情抽屉与重投影源/目标信息优先展示 `crsName`（缺省兜底 `EPSG:${srid}`）。

## 2. 当前待办（v1.8 三引擎兼容矩阵与左侧独立勾选改造）

控制面已将 `supportedEngines: ('openlayers' | 'cesium' | 'three')[]` 下发至 `GisLayerAdminView` 与 `GisLayerPublicView`（兼容矩阵真源见主契约 3.4 节）。请按已拍板的 **方案 A（各引擎独立勾选、不可用类禁用态）** 完成前端改造：

- [ ] **类型与兼容工具层（`src/types/domain.ts`、`src/utils/previewEngine.ts`）**
  - `GisLayer` / `OpenGisLayer` 增加可选字段 `supportedEngines?: PreviewEngine[]`。
  - 拆分兼容判断 `supportedEnginesForServiceType(serviceType)` / `isLayerSupportedByEngine(layer, engine)`（优先读取 `layer.supportedEngines`，缺省按本地兼容矩阵兜底：`wms_wmts`/`wfs` → `['openlayers', 'cesium']`，`mvt` → `['openlayers']`，`terrain`/`3dtiles`/`gravity_field` → `['cesium']`，`three_model` → `['three']`）与默认推荐 `recommendedPreviewEngine(serviceType)`。
  - `countPreviewEngineLayers(layers)` 改为按兼容矩阵交叉计数（如 `wms_wmts` / `wfs` 同时计入 OpenLayers 与 Cesium）。

- [ ] **`src/views/ExploreView.vue`（方案 A：各引擎独立勾选 + 不可用类禁用态）**
  - 将单一 `layerState[id].visible` 升级为按引擎隔离的 `visibleByEngine[engine][id]`（透明度仍可按图层共享或独立）。
  - **独自勾选规则**：在 OpenLayers 勾选的 `wms_wmts` / `wfs` 不会自动带入 Cesium，反之亦然，须在各自引擎下独自勾选才添加到当前画布。初始加载时，各引擎仅默认勾选其“原生专属”图层：OpenLayers 默认勾 `wms_wmts`/`wfs`/`mvt`，Cesium 默认勾 `terrain`/`3dtiles`/`gravity_field`（跨引擎 OGC 默认 `false`），Three.js 默认勾 `three_model`。
  - **不可用类禁用态**：当前引擎不支持的图层，左侧 `NCheckbox` 置为 `disabled`、视觉呈现未勾选+置灰样式，悬浮 tooltip 提示原因及推荐切换的引擎；同步禁用不可用操作（如 Three.js 下禁用 bbox 定位、不支持透明度的引擎/类型隐藏或禁用透明度滑块）；复制服务地址按钮保留。
  - **目录计数与全选**：目录头部计数显示 `已勾选可用数 / 当前引擎可用总数`，「全部显示 / 全部隐藏」仅针对当前引擎可用图层生效（跳过 `disabled` 图层）；分组仍按 5 类 `category` 稳定展示，标题清晰体现可用状态（如 `(0/N 可用)`）。
  - 传给 `MapWorkbench` / `CesiumWorkbench` / `ThreeWorkbench` 的图层列表按当前引擎的兼容矩阵严格过滤（`CesiumWorkbench` 放行 `wms_wmts` 与 `wfs`），且 `visible` 取对应 `visibleByEngine[activeEngine][id]`。

- [ ] **`src/components/CesiumWorkbench.vue` 新增 OGC 叠加能力**
  - `wms_wmts`：使用 `UrlTemplateImageryProvider`（对接 `/tiles/{slug}/{z}/{x}/{y}.png?v={styleVersion}`）挂入 `viewer.imageryLayers`，实时同步 `alpha = layer.opacity`，取消勾选或销毁时移除释放。
  - `wfs`：复用 `buildWfsFeatureRequest` 拉取 GeoJSON，通过 `Cesium.GeoJsonDataSource.load(..., { clampToGround: true })` 叠加，取消勾选时移除销毁，并接入点击要素属性表弹窗。

- [ ] **`src/views/LayerEditorView.vue` 预览引擎按钮联动**
  - 右侧三引擎切换按钮优先依据 `savedLayer.supportedEngines`（兜底本地兼容矩阵），对当前 `serviceType` 不支持的引擎置灰 `disabled` 并提示原因（如 `wms_wmts`/`wfs` 允许在 OpenLayers 和 Cesium 间切换，禁用 Three.js）。

- [ ] **验收标准**
  - `pnpm build`（`vue-tsc --noEmit && vite build`）零错误。
  - 验证 OpenLayers / Cesium / Three.js 切换时：左侧不可用图层 `disabled` 不可勾选；跨引擎 `wms_wmts` / `wfs` 在各自引擎独立勾选互不污染；顶部三引擎按钮计数与左侧目录计数/全选逻辑准确；Cesium 勾选 `wms_wmts` / `wfs` 可正常叠加、调整透明度（`wms_wmts`）与取消移除。

## 3. 近期已完成

- **v1.7（2026-12-22）**：五类资产收敛、`/explore` 优化、工作台 overview 单请求、导航与细节优化。详见 [归档第 8 节](./archive/2026-12-completed.md#L164)。
- **v1.6（2026-12-22）**：三引擎预览（OpenLayers / Cesium / Three.js）、`ThreeWorkbench.vue`、`CesiumWorkbench.vue` + 重力渲染。详见 [归档第 7 节](./archive/2026-12-completed.md#L127)。

## 4. 上游依赖与说明

- `ingest_three_model` / `ingest_gravity_field` 真实 Worker 执行、`/models` 与 `/gravity` 真实端点分别仍为 `gis-processor` / `gis-map-server` 待办；`reproject`/`simplify`/`contour` 真实 Worker 与 `/mvt` 端点仍为 v1.5 待办。
- v1.7 上游边界：`model_3d` 前端已接受 `.3ds`，控制面 `STANDALONE_MODEL_EXTENSIONS` 暂不含 `.3ds`。
