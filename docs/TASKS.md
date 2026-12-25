# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-25｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md)｜地质模型专题：`E:\projects\gis-console-server\docs\02-地质模型与配色贴图契约设计.md`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 0. v1.14 待办：移除公开地图门户，改造为控制台内置「图层预览」（全量调整位置与鉴权）

> 控制面已新增 `GET /api/v1/admin/layers/preview`（Bearer 鉴权），返回全部已启用公开/私有图层及 `datasetId`、`category`、`visibility`、`enabled`、`styleJson`、`serviceUrl`、`supportedEngines`、`folderId`、`folderName`（支持 `serviceType`、`visibility`、`folderId`、`includeSubfolders` 筛选）。`/api/v1/open/layers` 保留给外部客户端/桌面端使用，控制台内不再提供匿名公开地图入口。

- [ ] **路由与鉴权重构（`src/router/index.ts`）**
  - 移除匿名顶级路由 `/explore`（`meta.public`）。
  - 在 `ConsoleLayout`（`requiresAuth: true`）子路由下新增 `layers/preview`（务必置于 `layers/new` 与 `layers/:id` 之前，防止被动态段匹配），`name: 'layer-preview'`，`meta: { title: '图层预览' }`。
  - 保留 `/explore` 重定向至 `/layers/preview`（受登录守卫保护，未登录访问 `/explore` 或 `/layers/preview` 均跳转 `/login`）。

- [ ] **侧栏与布局功能位置重组（`src/layouts/ConsoleLayout.vue`）**
  - 移除侧栏底部分割线、`公开图层浏览` 独立菜单项及 `window.open('/explore', '_blank')` 逻辑。
  - 将原「图层与样式」升级为父级菜单组「**图层服务**」（`key: '/layers-group'`），下设子菜单：「图层与样式」（`/layers`）与「图层预览」（`/layers/preview`），改为控制台内路由切换。
  - 同步更新 `expandedKeys`（默认展开或在 `/layers*` 路由下自动展开）、`activeKey` 匹配规则，以及 `/layers/preview` 页面内容区满高、去多余内边距布局。

- [ ] **接口层与预览页内嵌改造（`src/types/domain.ts`、`src/api/layers.ts`、`src/views/LayerPreviewView.vue`）**
  - 新增 `GisLayerPreview` 类型与 `listPreviewLayers(params?: { serviceType?: string; visibility?: string; folderId?: number; includeSubfolders?: boolean })`，对接 `GET /api/v1/admin/layers/preview`。
  - 将原 `ExploreView.vue` 改造为内嵌于 `ConsoleLayout` 的 `LayerPreviewView.vue`：移除重复顶栏、Logo、「进入控制台」和独立主题按钮，保留页面内工具栏（刷新目录、筛选与三引擎切换）。
  - 同时展示已启用的**公开与私有**图层，卡片显示「公开 / 私有」标签，并支持按可见性与逻辑文件夹筛选。
  - 直接消费 `styleJson`，移除登录态二次拉取 `GET /api/v1/admin/layers/{id}` 与匿名降级纯色方案逻辑。
  - 私有图层前端请求（WFS、地质模型、3D Tiles 等）支持携带当前登录 Bearer 令牌（避免受网关鉴权拦截）。
  - 全页清理「公开地图」「公开图层」文案，统一使用管理员易懂的大白话。

- [ ] **联动入口与页面指引全量更新**
  - `src/views/DashboardView.vue`：第 04 步改为控制台内跳转 `/layers/preview`（移除 `external: true` / 新窗口打开），文案更新为「图层预览」。
  - `src/views/LayersView.vue`：增加「图层预览」快捷入口（行内或顶部按钮），支持携带 `?layer={id}` 直达预览页并自动选中定位对应图层。
  - `src/config/pageGuides.ts` & `src/layouts/ConsoleLayout.vue`：全局指引中将「公开图层浏览」改为「图层预览」并指向新菜单位置；将原 `EXPLORE_GUIDE_STEPS` 合并进 `CONSOLE_PAGE_GUIDE_MAP['layer-preview']`，统一由顶栏「页面指引」触发，移除独立 `PageGuideTour`。

- [ ] **验收标准**
  - `pnpm build` 零错误；未登录访问 `/explore` 或 `/layers/preview` 均跳转 `/login`；登录后可在「图层服务 → 图层预览」内叠加预览公开与私有图层、正常切换三引擎并读取地质样式。

## 1. v1.9 待办：资产命名、预切片 ZIP 上传与标准坐标系选择器

- [ ] **全站资产文案规范化**
  - 将前端面向用户的「栅格影像」统一改为「**栅格数据**」、「栅格地形」统一改为「**地形数据**」（`category` 枚举保持 `imagery` / `terrain` 不变）。
  - 排查范围：导航菜单、数据集列表/详情、上传弹窗、`/explore` 分组标题、工作台概览、任务中心、图层编辑页及提示文案。

- [ ] **栅格数据 / 地形数据支持上传预切片 `.zip` 包**
  - 上传弹窗选择 `imagery` 或 `terrain` 时，文件选择器 `accept` 增加 `.zip`。
  - 提示文案说明：栅格数据支持原始影像或 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片 `.zip`；地形数据支持原始 DEM 或 `layer.json` + `.terrain` / Terrain-RGB `.zip`。
  - 任务列表与详情补齐 `ingest_imagery_tiles`、`ingest_terrain_tiles` 中文标签。

- [ ] **数据工坊「坐标系重投影」改为标准坐标系下拉选择器**
  - `src/types/domain.ts` 新增 `CrsOption`，`GisDataset` 增加 `crsName?: string | null`。
  - 新增 `fetchCrsCatalog(params?: { q?: string; type?: string; group?: string })` 对接 `GET /api/v1/admin/crs`。
  - 重投影主交互改为按 `groupLabel` 分组的**可搜索下拉框**（展示 `name` + `code` + `areaOfUse`/分带提示，推荐项高亮），默认 `EPSG:4490`；保留「高级自定义 SRID」兜底入口（范围 `2000–100000`）。
  - 数据集列表、详情抽屉与重投影源/目标信息优先展示 `crsName`（缺省兜底 `EPSG:${srid}`）。

## 2. v1.8 待办：三引擎兼容矩阵与左侧独立勾选改造

- [ ] **类型与兼容工具层（`src/types/domain.ts`、`src/utils/previewEngine.ts`）**
  - `GisLayer` / `OpenGisLayer` 增加 `supportedEngines?: PreviewEngine[]`。
  - 拆分 `supportedEnginesForServiceType(serviceType)` / `isLayerSupportedByEngine(layer, engine)`（优先读 `layer.supportedEngines`，兜底兼容矩阵）与 `recommendedPreviewEngine(serviceType)`。
  - `countPreviewEngineLayers(layers)` 按兼容矩阵交叉计数（`wms_wmts` / `wfs` 同时计入 OpenLayers 与 Cesium）。

- [ ] **`src/views/ExploreView.vue`（方案 A：各引擎独立勾选 + 不可用类禁用态）**
  - 将 `layerState[id].visible` 升级为 `visibleByEngine[engine][id]`；跨引擎 OGC 图层互不自动带入。
  - 当前引擎不支持的图层置灰 `disabled` 并提示原因及推荐引擎；禁用不可用操作（如 Three.js 下禁用 bbox 定位）。
  - 目录头部显示 `已勾选可用数 / 当前引擎可用总数`，「全部显示 / 全部隐藏」仅作用于可用图层；向三个 Workbench 传参按兼容矩阵严格过滤。

- [ ] **`src/components/CesiumWorkbench.vue` 新增 OGC 叠加能力**
  - `wms_wmts`：使用 `UrlTemplateImageryProvider` 叠加 `/tiles/{slug}/{z}/{x}/{y}.png?v={styleVersion}`，同步 `alpha = layer.opacity`。
  - `wfs`：复用 `buildWfsFeatureRequest` 拉取 GeoJSON，通过 `Cesium.GeoJsonDataSource.load(..., { clampToGround: true })` 叠加并接入要素属性表弹窗。

- [ ] **`src/views/LayerEditorView.vue` 预览引擎按钮联动**
  - 优先依据 `savedLayer.supportedEngines`（兜底本地兼容矩阵）禁用不支持的引擎按钮并提示原因。

- [ ] **验收标准**
  - `pnpm build` 零错误；验证 OpenLayers / Cesium / Three.js 切换、独立勾选、计数/全选逻辑与 Cesium 叠加 OGC 图层均正常。

## 3. 上游依赖

- `ingest_imagery_tiles` / `ingest_terrain_tiles` 真实 Worker 执行待 `gis-processor` 完成；预切片栅格瓦片 `/tiles/` 直出分支待 `gis-map-server` 完成。
