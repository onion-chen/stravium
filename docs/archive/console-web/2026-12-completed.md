# 2026-12 已完成任务归档（gis-console-web）

> 归档日期：2026-12-20（最近更新 2026-12-28）。以下任务均已实现并通过验收；当前未完成任务见 [../../TASKS.md](../../TASKS.md)，稳定契约见 [../../contracts/console-web.md](../../contracts/console-web.md)。

## 1. 遗留修复

- [x] **OpenLayers 缩放与世界全貌视图**：`MapWorkbench.vue` 的 `View` 已包含 `showFullExtent: true`、`extent`（EPSG:3857）、`constrainOnlyCenter: false`、`constrainResolution: false`、`multiWorld: false`；默认视角、缩放与 fitGlobalExtent 验收见主契约文档 **5.9**，截图 `logs/e2e/ol-world-fit/`。
- [x] **横向标准属性表**：`GetFeatureInfo` 弹窗为 `thead` 字段名列（要素 ID 首列 + 合并属性列）、每条要素占 `tbody` 一行的横向标准表；支持横纵滚动、固定表头/首列、长文本折行、复制单元格/ID/整表、隐藏空值列、深浅主题、默认折叠调试入口；已加宽至 `min(1100px, calc(100% - 24px))`。验收见主契约文档 **5.11**，截图 `logs/e2e/feature-table-horizontal/`。

## 2. 引入 Cesium 三维视图

- [x] 安装 `cesium@^1.148.1`；通过 `scripts/copy-cesium-assets.mjs` 将 Workers/Assets/ThirdParty/Widgets 静态拷贝到 `public/cesium`；Cesium 仅在 `loadCesium()` 中动态 `import('cesium')`，`ExploreView` / `LayerEditorView` 通过 `defineAsyncComponent` 懒加载，首屏不加载三维引擎（构建产物中 Cesium 为独立异步 chunk）。
- [x] 新增 `src/components/SceneWorkbench.vue`（Cesium Viewer 封装）：
  - [x] 禁用多余默认小部件（animation / baseLayerPicker / fullscreen / geocoder / home / infoBox / navigationHelp / sceneModePicker / selectionIndicator / timeline），并移除 Cesium 默认实体拾取/双击/右键/鼠标移动处理器；支持深色/白色主题背景联动；支持「无底图 / OSM」底图切换。
  - [x] 支持加载 terrain：`CesiumTerrainProvider.fromUrl`（由 `/terrain/{slug}/layer.json?v={styleVersion}` 正确换算服务根地址，避免 layer.json 双拼）；无地形/失败回退椭球并在场景内提示。
  - [x] 支持加载 3dtiles：`Cesium3DTileset.fromUrl`，自动 `viewer.zoomTo(tileset)`；按图层可见性/地址/版本变更自动清理并重载；错误在场景内提示。
  - [x] 支持点击白模要素高亮（琥珀色 `#fbbf24`，保存/恢复原色）并展示横向标准属性表（复用 5.11 表样式、复制与折叠调试入口）；兼容 `Cesium3DTileFeature` / `ModelFeature`，新增 `src/utils/sceneFeatures.ts`。
- [x] `/explore`：存在 terrain 或 3dtiles 图层时显示「2D（OpenLayers）/ 3D（Cesium）」切换，3D 场景自动叠加当前可见的 terrain / 3D Tiles；无 3D 图层时不显示切换、不加载 Cesium；`LayerEditorView` 对 terrain / 3dtiles 图层提供 2D/3D 切换并支持 `?view=3d` 直达；`LayersView` 提供「3D 预览」快捷入口。
- **验收**：Playwright 36/36 通过（mock Cesium 引擎真实初始化、terrain/3D Tiles 请求、深/浅主题、OSM、可见性联动、真实 canvas 点击→高亮→横向属性表→复制/调试/清除高亮、LayerEditor 3D、真实 `/explore` 无 Cesium 懒加载与 GetFeatureInfo 回归）；`vue-tsc --noEmit`、`pnpm build` 退出码 0。详见主契约文档 **5.12**，截图 `logs/e2e/cesium-extrude/`（`01`–`05`）。

## 3. 矢量数据生成白模（`extrude_3dtiles`）

- [x] 接口契约：调用既有 `POST /api/v1/admin/jobs`，`jobType='extrude_3dtiles'`，`params` 支持 `heightField / baseHeightField / heightScale / defaultHeight / outputName / color`；已按后端 `GisJobServiceImpl.prepareExtrude3dTilesJob` 核对字段校验、派生 `model_3d` 数据集、heavy 队列、默认值与 `datasetId=派生目标 ID` 行为；契约写入主文档 3.3.1。
- [x] 矢量数据集详情/操作栏新增「生成白模」入口与弹窗（`Extrude3dModal.vue`）：
  - [x] `heightField` 必填下拉（读取详情 `metaJson.fields`；列表行未带字段时通过详情刷新）；`baseHeightField` 可选（留空不发送）。
  - [x] 配置 `heightScale`（默认 1.0）、`defaultHeight`（默认 10.0）、`outputName`（默认源数据集名（白模））、`color`（默认 #E2E8F0）；字段校验、必填校验、错误保留弹窗可重试。
  - [x] 提交成功提示并跳转任务中心（`/jobs?datasetId={job.datasetId}`），提示完成后到「三维模型数据集」查看/发布；非 ready 矢量数据集禁用入口。
- [x] `JobsView.vue` 矢量数据集推荐算子加入 `extrude_3dtiles`（「矢量挤出白模 (extrude_3dtiles)」），选择后自动填充参数模板，补充白模提示文案与 heavy 队列说明。
- **验收**：Playwright 21/21 通过（字段/默认值/必填校验/完整载荷/默认值+省略可选字段/JobsView 推荐与模板/详情抽屉入口/HTTP 400 保留弹窗）；`vue-tsc --noEmit`、`pnpm build` 退出码 0。详见主契约文档 **5.13**，截图 `logs/e2e/cesium-extrude/`（`06`–`09`）。
- 说明：真实白模产物端到端生成依赖 `gis-processor` 的 `extrude_3dtiles` 算子（属于 processor 的另行任务）；为避免污染真实库，本轮前端提交未创建真实派生数据集/任务，契约通过 mock 与后端源码核对验证。

## 4. 新增模块：「数据工坊」中心（`/processing`）+ 影像瓦片切片 / 三维模型格式转换前端接入（2026-12-21）

> 注：本节为初版（四卡片 + Tab 铺表单）验收记录；同日后续由第 5 节更名为「数据工坊」并重构为 3 步向导，当前实现以主契约 4.7 / 5.15 为准。

- [x] **导航与路由**：在侧边栏新增独立一级菜单 **「数据工坊」**（路由 `/processing`，英文副标 `Data Studio`，`ConstructOutline`，`activeKey` 高亮），集中承载影像切片、地形切片、三维模型格式转换与矢量白模挤出四大加工卡片（统一调用既有 `POST /api/v1/admin/jobs`，无新增后端 REST 路由）。
- [x] **四个独立加工卡片 / Tab**（`role="tablist"`，默认激活影像切片）：
  - [x] **影像切片**：
    - [x] `build_cog`：选择 `ready` 影像数据集生成云优化影像 COG（`params:{}`）。
    - [x] **`build_imagery_tiles`**（新增，默认子模式）：选择 `ready` 影像数据集，配置 `minZoom`（0–22，默认 0）、`maxZoom`（0–22，默认 14，min ≤ max）、`format`（`png`/`webp`/`jpg`，默认 png）、`tileSize`（256/512，默认 256）、`resampling`（`bilinear`/`nearest`/`cubic`，默认 bilinear）、`outputName`（可选，留空省略）；成功后提示派生影像数据集并指引到「栅格影像数据集」。
  - [x] **地形切片**：
    - [x] `build_terrain`：选择 `ready` terrain 数据集，配置目标格式（`terrain_rgb` Terrain-RGB 推荐 / `quantized_mesh` Quantized-Mesh，后者提示当前 `gis-processor` 尚未集成工具）、`minZoom`（默认 0）/`maxZoom`（默认 10，0–22）等参数；载荷 `{format,minZoom,maxZoom}`。
  - [x] **三维模型格式转换（`convert_model_3d`）**（新增）：
    - [x] 选择 `ready` model_3d 数据集，配置 `targetFormat`（`glb`/`gltf`/`obj`/`3dtiles`，默认 glb）、`upAxis`（`Y`/`Z`，默认 Y）、`scale`（默认 `1.0`，>0）、`draco` 压缩开关（默认关）、`outputName`（可选，留空省略）；缺 `rawKey` 时提示；成功后提示派生三维模型数据集并指引到「三维模型数据集」。
  - [x] **矢量白模挤出（`extrude_3dtiles`）**：抽取并内联复用 `Extrude3dForm.vue`（与「生成白模」弹窗同一表单/校验/默认值/载荷/成功提示）；`Extrude3dModal.vue` 保留为弹窗壳，原数据集页入口/标题/按钮/默认输出名/提交后跳转行为回归通过。
- [x] **最近加工记录**：页面下方 `NDataTable` 仅展示 `PROCESSING_JOB_TYPES`（build_cog / build_imagery_tiles / build_terrain / convert_model_3d / extrude_3dtiles）任务；含任务号+jobType+中文标签、状态、进度条、关联数据集（源回写/派生目标）、创建时间、操作（查看任务 → `/jobs?datasetId=`；查看数据集 → `/datasets/{category}?datasetId=`；`succeeded` 去发布 → `/layers/new?datasetId=`）；提交后停留本页即时出现并高亮新任务；活动任务每 3s 轮询，全部完成后停止轮询并静默刷新 ready 数据集；空态/刷新记录/查看全部任务齐备。
- [x] **关联页面增强**：`DatasetsView` 支持 `?datasetId=` 自动拉取详情并打开右侧抽屉（供最近记录查看/发布派生数据集）；`JobsView.vue` 的算子类型、推荐下拉、标签、提示文案与默认参数模板补齐 `build_imagery_tiles`（「影像瓦片切片 (build_imagery_tiles)」）与 `convert_model_3d`（「三维模型格式转换 (convert_model_3d)」），并把 `build_terrain` 模板更新为 `{format:'terrain_rgb',minZoom:0,maxZoom:10}`；两新算子均走 `heavy` 队列。
- [x] **文档契约**：主契约更新允许 jobType、新增 3.3.2（`build_imagery_tiles` 参数/派生数据集/目标 ID/产物）与 3.3.3（`convert_model_3d` 参数/派生数据集/产物）、4.1 侧栏、4.3 推荐/模板、4.7 数据工坊、5.14 更新记录；无遗留 `- [ ]`。
- **验收**：`vue-tsc --noEmit` exit 0；`pnpm@9.15.5 build` exit 0（17.42s，`ProcessingView` 异步 chunk 42.68 kB / gzip 12.32 kB，`Extrude3dForm` 共享 chunk 9.33 kB，Cesium 仍为独立异步 chunk，入口 index 112.87 kB）；Playwright（隔离真实库的 mock 控制面）**42/42** 项通过，覆盖四卡片/默认值/全部校验/严格 POST 载荷/可选字段省略/白模内联表单与旧弹窗回归/最近记录过滤与轮询/三个跳转入口/`?datasetId=` 自动抽屉/JobsView 推荐模板与提交/浅色主题，全程无页面异常；真实后端只读核对在线与公开图层（3 个公开层）无回归，未提交真实加工任务或派生数据。
- **说明**：`build_imagery_tiles` 与 `convert_model_3d` 的真实产物生成依赖 `gis-processor` 的新算子（另行任务）；本轮前端已按控制面 `GisJobServiceImpl` 校验/派生产物契约完成，真实端到端联调待 processor 算子就绪后进行。初版堆叠式页面截图已由第 5 节向导重构截图取代并清理，当前截图见 `logs/e2e/data-studio/`。

## 5. 「数据工坊」更名 + 3 步向导重构 + 全站页面表单去堆砌（2026-12-21）

### 5.1 模块更名与英文副标
- [x] 侧边栏一级菜单、`/processing` 页面标题/顶栏、路由 `meta.title`、页面 h2、提示文案与相关注释/文档中的旧名统一改为 **「数据工坊」**；英文副标改为 **`Data Studio`**（原英文副标不再使用）；路由路径 `/processing`、name 与内部 `PROCESSING_JOB_TYPES` 等代码标识保持不变。
- [x] 历史章节（主契约 5.14、归档第 4 节）同步更名并加注「初版实现，后续由本节的向导重构取代」；全仓 `src`/`docs` 已无旧品牌字符串。
- [x] 回归：侧栏「数据工坊」高亮正常，既有 `/processing` 入口/深链与「生成白模」弹窗/任务中心/数据集页回归通过。

### 5.2 「数据工坊」（`/processing`）向导式重构
- [x] **首页仅展示 4 张简洁工具卡**（影像瓦片切片 `build_imagery_tiles` / 地形切片 `build_terrain` / 三维模型格式转换 `convert_model_3d` / 矢量生成白模 `extrude_3dtiles`）：每卡仅含图标、名称、1 句用途说明、`输入 → 输出` 标签与「开始」按钮；首页无任何表单控件（含 `NForm`/输入/选择器）。点击卡片任意区域或「开始」进入向导；`?tool=imagery|terrain|model|extrude` 支持深链，`?datasetId=` 可预选源数据（供「数据集详情 → 去数据工坊」联动）。
- [x] **3 步聚焦向导**：居中 `max-w-3xl` 容器；顶部 `NSteps`（选择源数据 / 配置参数 / 确认并提交）与「返回工具列表」（清理查询参数）；一次只做一件事。
  - [x] **第 1 步 选择源数据**：仅请求当前工具类别、`status=ready` 的数据集并以单选卡片展示；不混入其他类别或非 ready 数据；未选源点击下一步给出内联错误；空状态提供「去上传数据集」按钮，跳转对应 `/datasets/{category}`；支持刷新列表。
  - [x] **第 2 步 配置参数**：默认只露出 2–4 个核心参数；低频参数全部收进默认折叠的「高级选项」（`v-if`，收起时不渲染），提供中文标签/提示与合理默认值：
    - 影像瓦片切片：核心 `minZoom=0` / `maxZoom=14` / `format=png` / 可选 `outputName`；高级 `tileSize=256`（256/512）、`resampling=bilinear`（bilinear/nearest/cubic）。
    - 地形切片：核心 `format=terrain_rgb`（Terrain-RGB 推荐；Quantized-Mesh 选择时警示当前镜像未集成工具）/ `minZoom=0` / `maxZoom=10`；高级折叠区说明无额外参数。
    - 三维模型格式转换：核心 `targetFormat=glb` / `upAxis=Y` / 可选 `outputName`；高级 `scale=1.0`、`draco=false` 开关。
    - 矢量生成白模：核心 `heightField`（必填，来源 `metaJson` 字段，支持搜索/手输）/ `heightScale=1.0` / `defaultHeight=10.0` / `outputName=源名称（白模）`；高级 `baseHeightField`（可选，留空不发送）、`color=#E2E8F0`；字段/校验/载荷与既有 `Extrude3dForm` 弹窗契约保持一致。
    - 校验（必填/0–22 整数/min ≤ max/枚举/scale>0/heightScale>0/字段名正则/颜色 hex/outputName≤160）失败停留当前步并中文提示；修正即清除对应错误。
  - [x] **第 3 步 确认并提交**：按「源数据 → 处理方式 → 关键参数 → 输出数据集名称」四段摘要展示源数据集、工具与 `jobType`、全部生效参数（含高级项/默认值）、生效输出名称与派生/回写说明；`确认并提交` 统一调用既有 `POST /api/v1/admin/jobs`（无新增后端 REST 路由）；接口失败保留页面、内联提示并可重试。
  - [x] **成功引导**：展示任务编号、处理方式/`jobType`、输出数据集、状态（StatusBadge）与后续发布指引，并提供「查看任务进度」→ `/jobs?datasetId=<目标ID>`、「返回工坊」→ 首页工具列表、「再处理一个」→ 同工具重置到第 1 步（清空源选择、参数恢复默认、重新拉取 ready 源）三个入口；toast 与最近任务即时更新。
  - [x] **载荷严格校验**：影像 `{minZoom,maxZoom,format,tileSize,resampling,outputName?}`；地形 `{format,minZoom,maxZoom}`；模型 `{targetFormat,upAxis,scale,draco,outputName?}`；白模 `{heightField,baseHeightField?,heightScale,defaultHeight,outputName,color}`；数字为 number、draco 为 boolean，可选 `outputName`/`baseHeightField` 留空省略。
- [x] **最近任务区收敛**：置于首页卡片网格下方，紧凑列表默认展示最近 **5** 条 `PROCESSING_JOB_TYPES` 任务（过滤非加工任务）；含任务号/中文标签/raw jobType/时间/类别与目标数据集/状态/进度条/操作（查看任务、查看数据集、成功任务去发布）；活动任务每 3s 自动轮询、全部结束停止并刷新，本次提交行高亮；提供「查看全部任务 → `/jobs`」与空态；最近任务与向导提交共用宽松的 size=100 拉取后本地过滤（最多保留 20 条、首页取 5 条）。
- [x] **兼容/主题**：`build_cog` 不再占用数据工坊卡片，仍保留在 JobsView 影像数据集推荐算子；「生成白模」弹窗、数据集详情两处入口保持原行为；首页工具卡、向导、数据集选择、高级折叠、摘要、成功页、最近任务全部适配深色/白色主题与响应式。

### 5.3 全站页面表单去堆砌与渐进式引导
- [x] **LayerEditorView.vue**：左侧改为分段 Tab —— ① 基础配置（默认 4 项：关联数据集、图层名称、服务类型、协议版本）；② 样式配置（仅 `wms_wmts` 出现 Tab，样式字段默认不铺开；WFS/terrain/3dtiles 不渲染样式 Tab/字段）；③ 高级选项默认折叠（slug 自动生成/校验与冲突提示、minZoom/maxZoom、visibility、enabled）。保存按钮始终可见；基础校验失败先提示、折叠的 slug 为空/非法或 `minZoom > maxZoom`/`40901` 冲突时自动展开高级区；名称变更自动生成合法 slug，手动修改后不覆盖；载荷字段/顺序与既有行为保持一致。自测 87/87。
- [x] **DatasetsView.vue**：工具栏移除与状态芯片重复的「筛选状态下拉框」，仅保留状态芯片（全部/就绪/处理中/失败，带数量）+ 搜索框 + 搜索/刷新 + 上传按钮；分页/四类页面/搜索/`?datasetId=` 自动详情/删除/生成白模/提交处理任务等保留。详情抽屉分层：顶部摘要 + 快捷入口（去数据工坊、发布图层、矢量生成白模；非 ready 禁用并说明原因）+ 基本信息常显 + 默认折叠「技术元数据」（rawKey/artifactKey/tableName/metaJson）；`去数据工坊` 按类别映射 `?tool=` 并带 `datasetId` 自动预选。
- [x] **DatasetUploadModal.vue**：默认仅拖入/选择文件 + 数据集名称（自动从文件名预填，可修改）+ 上传；上传方式（默认预签名直传 / 后端直传 ≤100MB）与说明收进默认折叠「高级选项」；保留 `presign → PUT → createDataset` 默认链路、`40001` 自动降级、格式/大小校验、进度/错误反馈、失败同弹窗重试、上传中禁关闭与关闭重置；文件选择可替换。自测 90/90。
- [x] **JobsView.vue**：主按钮「新建任务」跳转数据工坊；原提交弹窗改为次级「高级自定义任务」；原始 JSON 参数编辑器「任务参数 params（JSON）」默认折叠在「高级选项」内（折叠不渲染 textarea，但仍自动填充模板可直接提交；展开可编辑/校验；折叠时校验失败自动展开）；弹窗内滚动 + 去数据工坊入口；保留筛选/轮询/详情抽屉/重试/取消/算子模板与 `datasetId`、`openCreate=1` 兼容。
- [x] **ApiKeysView.vue**：主体精简为密钥列表 + 「签发密钥」/「接入指引」/「刷新」；QGIS / ArcGIS / CesiumJS / curl 接入指引迁入默认关闭的右侧抽屉（标题「客户端接入指引（QGIS / ArcGIS / Cesium）」，分节折叠与复制保留）；签发、一次性明文 plainKey 弹窗、吊销二次确认等既有行为保留。JobsView+ApiKeys 自测 125/125。
- [x] **DashboardView.vue**：卡片 8→3+页头，突出单卡「快速开始」4 步（上传数据 → 数据工坊 → 发布图层 → 地图预览；真实链接，动态「建议下一步」）、单卡「核心指标 + 服务连通性」、紧凑「最近异步处理任务」；保留原 11 项 list 查询与 ping、刷新、加载骨架、分项失败降级（`—`/告警/重试）、空态、响应式与明暗主题。自测覆盖全成功/空/失败/部分失败/服务降级/加载/窄屏/浅色并核对真实后端只读数据。
- [x] **全站验收**：逐页检查默认表单密度（Dashboard/数据工坊/数据集列表/上传/详情/图层编辑/任务中心/API Key）与深色/白色主题；`vue-tsc --noEmit` exit 0；`pnpm@9.15.5 build` exit 0。

### 5.4 本轮验收
- **类型/构建**：`vue-tsc --noEmit` exit 0；`pnpm@9.15.5 build` exit 0（18.84s）。主要 chunk：`ProcessingView` 55.18 kB（gzip 16.19；含向导/工具元数据）、`DatasetsView` 39.35 kB、`LayerEditorView` 25.92 kB、`DashboardView` 20.29 kB、`JobsView` 20.04 kB、`ApiKeysView` 11.96 kB、入口 `index` 113.07 kB；`Cesium` 仍为独立异步 chunk（5,034.48 kB），未进首屏。
- **Root 集成验收（mock 隔离真实库）**：
  - `logs/e2e/studio-wizard.mjs`（临时脚本，已清理）**48/48**：更名/侧栏/Home 4 卡无表单、最近任务 5 条上限与过滤、空状态去上传、四工具核心/高级折叠/校验/严格载荷/可选字段省略、摘要四段、成功三引导与跳转、深链/卡片点击/返回工具列表、深/白主题；无页面异常。
  - `logs/e2e/sitewide-refactor.mjs`（临时脚本，已清理）**23/23**：Dashboard 四步链接与指标、数据集工具栏去重/详情分层/技术元数据折叠/去数据工坊预选/发布图层到图层编辑、上传弹窗极简与文件名预填/高级折叠、LayerEditor 基础/样式仅 WMS/高级折叠/WFS 隐藏样式、JobsView 新建任务跳转与高级 JSON 折叠模板、ApiKeys 接入指引抽屉、浅色主题；无页面异常。
- **各子任务自测**：LayerEditor 87/87；DatasetsView+UploadModal 90/90；JobsView+ApiKeys 125/125；Dashboard 全状态矩阵 + 真实后端只读回归；均无 pageerror/console error（Dashboard 仅既有 favicon 404）。
- **真实环境**：未向真实库提交加工任务/修改数据；Dashboard 真实只读核对通过（数据集/任务/图层/服务 3/3）；S3 直传/CORS 与本地 `local` 降级仅 mock 验证，建议在真实对象存储环境补一次联调。
- **截图/证据**：`logs/e2e/data-studio/`（`01-home.png`、`02-step1-empty.png`、`03-step1-source.png`、`04-step3-terrain.png`、`05-step2-imagery-core.png`、`06-step2-imagery-advanced.png`、`07-step3-imagery.png`、`08-success-imagery.png`、`09-step2-model-core.png`、`10-step2-model-advanced.png`、`11-step2-extrude-core.png`、`12-step2-extrude-advanced.png`、`13-step3-extrude.png`、`14-success-extrude.png`、`15-light-home.png`、`16-light-wizard-step2.png`）；`logs/e2e/sitewide-refactor/`（12 张）；子任务证据 `logs/e2e/layer-refactor/`（16 张）、`logs/e2e/datasets-upload-refactor/`（26 张）、`logs/e2e/jobs-apikeys-refactor/`（23 张 + report.txt）、`logs/e2e/dashboard-refactor/`（13 张 + verification.log）。
- **说明**：`build_imagery_tiles` / `convert_model_3d` 的真实 Worker 执行仍依赖 `gis-processor` 的另行任务；数据工坊、控制面校验与派生数据集提交链路已按契约对齐。旧 `logs/e2e/processing-center/` 初版堆叠截图已清理，以本节新截图为准。

## 6. v1.5 前端适配：空间分析算子（reproject / simplify / contour）+ MVT 矢量瓦片（2026-12-21）

> 触发：上游 `gis-console-server` 已落地 v1.5 控制面（`V5__mvt_service_type.sql` + 三算子校验/派生 + `mvt` 服务类型）；`gis-processor` 的三个 Worker 算子与 `gis-map-server` 的 `/mvt` 端点仍为各自 v1.5 TASKS 待办。本轮前端主动按控制面契约适配，不改后端/地图服务/处理器；当前无未完成任务。

### 6.1 数据工坊「空间分析」工具组

- [x] **工具与首页**：在既有「数据加工」4 工具之外新增「空间分析」3 工具——**坐标系重投影**（`reproject`）、**矢量抽稀简化**（`simplify`）、**DEM 等高线提取**（`contour`）；首页两组共 **7 张极简卡**（`data-tool-group="processing|analysis"`；顺序 imagery/terrain/model/extrude/reproject/simplify/contour；xl 4+3 列、md 2 列、mobile 1 列）；`?tool=` 深链与 `datasetId` 预选支持新键；首页仍无表单、最近任务仍最多 5 条；Hero 统计 `07 TOOLS / 04 加工 · 03 分析`。
- [x] **多类别源数据**：`StudioToolMeta` 新增 `group`、`categories[]`、`uploadLinks[]`；向导第 1 步按 `categories` 并行拉取并合并、只保留 `ready`；`reproject` 同时展示 ready 的 vector + imagery（按实际类别标识；空态提供「去矢量数据集」/「去栅格影像数据集」双入口）；`simplify` 仅 vector、`contour` 仅 terrain。
- [x] **reproject**：核心 2 项——`targetSrid`（整数 `2000–100000`，默认 `4490`）、`outputName` 可选（placeholder 动态显示默认 `源名称（EPSG:{targetSrid}）`）；高级折叠区提示无额外参数。派生**同类别**数据集、`srid=targetSrid`，默认输出名 `源名称（EPSG:{targetSrid}）`；严格载荷 `{ targetSrid, outputName? }`（默认 `{targetSrid:4490}`，`outputName` 留空省略）。
- [x] **simplify**：核心 3 项——`tolerance`（>0 有限数，默认 0.0001；step 0.0001/precision 6）、`preserveTopology`（NSwitch 默认开启）、`outputName` 可选（默认 `源名称（抽稀）`）；严格载荷 `{ tolerance, preserveTopology, outputName? }`（默认 `{tolerance:0.0001,preserveTopology:true}`）；派生 vector。
- [x] **contour**：核心 3 项——`interval`（>0，默认 50.0 米；step 5/precision 2）、`elevationField`（默认 `elevation`，必填且 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`）、`outputName` 可选（默认 `源名称（等高线）`）；严格载荷 `{ interval, elevationField, outputName? }`（默认 `{interval:50,elevationField:'elevation'}`）；由 terrain 派生 vector。
- [x] **统一交互与校验**：三工具均默认折叠高级选项（提示无额外高级参数）、2–3 个核心字段、中文提示/范围；非法 SRID、`tolerance<=0`、`interval<=0`、非法/空 `elevationField`、`outputName>160` 停留当前步并内联错误，修改即清除；四段摘要显示 `EPSG:{srid}` / 保留拓扑开关 / `interval 米` 与字段名、默认输出名、派生类别说明；成功三引导（查看任务进度 / 返回工坊 / 再处理一个）、toast、`再处理一个` 参数重置与 `返回工坊` 清理 query 全部验证。
- [x] **最近任务**：`PROCESSING_JOB_TYPES` 增三算子；reproject 图标/强调色 sky、类别「重投影」，simplify violet「矢量」，contour rose「矢量」；`reproject` 的「查看数据集」动态解析类别——`getDataset(datasetId)` 成功后跳 `/datasets/{category}?datasetId=`，失败回退 `/jobs?datasetId=`；simplify/contour 直接跳 `/datasets/vector?datasetId=`；`查看任务`、成功去发布保持不变。
- [x] **JobsView**：vector 推荐增 `simplify` + `reproject`、imagery 增 `reproject`、terrain 增 `contour`；模板 `simplify {tolerance:0.0001,preserveTopology:true}`、`reproject {targetSrid:4490}`、`contour {interval:50,elevationField:'elevation'}`（折叠态可直接提交）；三条新提示说明适用范围、默认值/范围、派生类别、完成去向、heavy；任务类型列改用 `JOB_TYPE_LABELS`（含 raw code；`data-job-type` 保留；宽度 230、scroll-x 1120）。旧算子模板/提示/引导/高级折叠保持。

### 6.2 MVT 矢量瓦片服务（v1.5 / V5）

- [x] **类型/元数据**：`ServiceType` 增 `mvt`；`SERVICE_TYPE_LABELS` 增「矢量瓦片 (MVT)」、版本仅 `1.0`（默认、前缀 `MVT`）；`CATEGORY_SERVICE_TYPES.vector` 增 `mvt`；`buildServiceUrl` 返回 `/mvt/{slug}/{z}/{x}/{y}.pbf?v={styleVersion}`；`StatusBadge` 展示 `MVT 1.0`；`serviceVersion` 规范化回退 1.0。
- [x] **发布与列表**：`LayerEditorView` 对 vector 数据集展示 MVT 选项，选中后协议版本自动 `MVT 1.0`，无「样式配置」Tab/样式字段；POST 载荷含 `serviceType:'mvt'`、`serviceVersion:'1.0'`、**无 `style`**；创建后跳转 `/layers/{id}`，2D 预览提示 MVT 地址并由 MapWorkbench 发起 `.pbf?v=1` 请求；`LayersView` 筛选自动出现 MVT、行展示 `MVT 1.0`、复制服务地址为 `/mvt/...pbf?v={styleVersion}`；WMS/WFS/terrain/3dtiles 原行为保持。
- [x] **公开浏览与渲染**：`ExploreView` 按服务类型分组出现「矢量瓦片 (MVT)」/`mvt · n`；MVT 卡片支持显隐、透明度、定位、复制地址；`MapWorkbench` 新增 `VectorTileLayer + VectorTileSource + MVT` 叠加：优先 `serviceUrl` 否则回退同源 `/mvt` 模板，使用 MVT 主题色（深 `#a78bfa` / 浅 `#7c3aed`）填充+描边，随主题刷新；`minZoom/maxZoom`、透明度、显隐联动；MVT 不参与 WMS/WFS 点查，不影响 terrain/3dtiles 的 2D/3D 切换；404/空瓦片不白屏。
- [x] **文案/指引**：Dashboard 图层服务文案、`Explore` 顶栏、`ApiKeysView` `ogc:read` 文案含 MVT；接入指引抽屉新增「MVT 矢量瓦片（MapLibre / OpenLayers / QGIS）」章节（URL、`X-API-Key`、`transformRequest`、依赖 gis-map-server v1.5），原 QGIS/ArcGIS/Cesium/curl 章节保留。

### 6.3 验收与证据

- **类型/构建**：`vue-tsc --noEmit` exit 0；`pnpm build` exit 0（20.51s，5993 modules；`ProcessingView` 72.35 kB / gzip 20.07，`JobsView` 23.13 kB，`LayerEditorView` 26.39 kB，`MapWorkbench` 共享 410.42 kB，`Cesium` 仍独立异步 5,034.48 kB）。
- **Root Playwright（mock 隔离真实库；最终代码复跑）**：
  - `v15-analysis` **29/29**：首页 7 卡两组；reproject 合并源列表/默认与影像自定义/校验/摘要/严格载荷；simplify 校验/关闭拓扑/严格载荷；contour 双字段校验/严格载荷/省略 outputName；最近任务 4 行、reproject 动态跳转 `/datasets/vector?datasetId=57` 并自动开详情；JobsView 三算子推荐/模板/提示；深链预选影像；浅色主题；无 pageerror。截图 13 张 + `results.log`。
  - `v15-mvt` **15/15**：静态契约；LayersView MVT 筛选/`MVT 1.0`/复制 URL；LayerEditor 选 MVT→版本 `MVT 1.0`→无样式 Tab→POST 严格载荷（无 `style`）→创建后预览提示与实际 `/mvt/layer-101-11ubkxa/{z}/{x}/{y}.pbf?v=1` 请求；Explore 分组/MVT 透明度滑块（2 个）/实际 `/mvt/city-buildings-mvt/{z}/{x}/{y}.pbf?v=3` 请求/显隐；Dashboard 与 API Key 文案；浅色主题；无 pageerror。截图 5 张 + `results.log`。
  - 临时 `.mjs` 脚本/原始运行日志已清理；保留结果日志/JSON 与截图。
- **子任务全量 mock**：**215/215**（12 条 POST 载荷全等断言；既有 imagery/model/extrude 精确载荷回归；reproject 动态类别成功/回退；JobsView 折叠态直接提交；深浅主题）；vue-tsc exit 0；临时脚本/日志清理，保留 48 张截图 + `report.txt`。
- **证据目录**：`logs/e2e/analysis-tools-refactor/`（48 张 + report.txt）、`logs/e2e/v15-analysis/`（13 张 + results.log/results.json）、`logs/e2e/v15-mvt/`（5 张 + results.log/results.json）。
- **真实环境/边界**：仅只读核对 5173/8081/8082 在线，未向真实库提交任务或派生数据；`reproject`/`simplify`/`contour` 的真实 Worker 执行与 `/mvt` 端点真实瓦片待上游 v1.5 任务完成（前端已按控制面契约对齐，MVT 用 mock 空瓦片验证 URL/图层/网络，不验证真实瓦片内容）；`GetLegendGraphic` 属 map-server 另行任务，未新增图例 UI；S3/CORS/live 联调建议在真实环境补测。

## 7. v1.6：三引擎预览（OpenLayers / Cesium / Three.js）+ 六类数据管理 + Cesium 重力场/时变场（2026-12-22）

> 上游 `gis-console-server` V6 已落地（`three_model` / `gravity_field` 资产、`three_model` / `gravity_field` 1.0 服务、`ingest_three_model` / `ingest_gravity_field` 自动入库、`model_3d` 可发 `three_model`）；`gis-processor` 两入库算子与 `gis-map-server` `/models`、`/gravity` 端点仍为各自 v1.6 待办。本轮按 v1.6 TASKS 完成前端全部内容，后端/地图服务/处理器未改；当前无未完成任务。

### 7.1 三引擎预览与 ThreeWorkbench

- [x] 依赖 `three@0.188.0` + `@types/three@0.188.0` 安装；`vite.config.ts` 新增 `/models`、`/gravity` → `127.0.0.1:8082` 代理；新增 `utils/previewEngine.ts`（引擎标签/提示、`recommendedPreviewEngine`、`recommendedEngineForLayers`）。
- [x] 新增 `components/ThreeWorkbench.vue` + `utils/threeModel.ts`：加载 `.glb/.gltf/.obj/.fbx/.stl/.ply`（GLTFLoader/FBXLoader/OBJLoader/可选 MTLLoader/STLLoader/PLYLoader）；`OrbitControls` 拖拽/缩放/平移/触屏；自动居中 + 相机适配 + 重置视角；灯光/网格/坐标轴/线框/自动旋转/深浅主题联动；glTF `AnimationMixer`（默认首段、列表/切换/播放暂停）；HUD 顶点/三角面/网格/动画数+名称/时长；多模型切换、加载/错误/空态/重试/窄屏/卸载释放/慢请求竞态；`defineExpose(getState)` 与 `data-three-*` 钩子。
- [x] `ExploreView` 与 `LayerEditorView` 预览框提供 **OpenLayers / Cesium / Three.js** 三引擎按钮（`data-preview-engine`、`data-active-engine`、`data-recommended-engine`、推荐标识），按当前（可见）图层 `serviceType` 智能推荐并支持手动切换（用户选择后保持；保存后类型变化重新推荐）；无匹配图层时显示对应工作台空态；`?view=3d` 兼容（自动进入推荐引擎）；`LayersView` 新类型提供 `3D 预览` 快捷入口。

### 7.2 数据管理六类扩展（Three.js 模型 / 重力场·时变场）

- [x] 核心共享：`AssetCategory` / `ServiceType` 增 `three_model`、`gravity_field`；`JobType` 增 `ingest_three_model`、`ingest_gravity_field`；`CATEGORY_LABELS`、`DATASET_CATEGORY_PAGES`、`DATASET_CATEGORY_PAGE_LIST`、路由 `/datasets/three_model`、`/datasets/gravity_field`、侧栏菜单图标/顺序、`SERVICE_TYPE_LABELS`、版本/默认值/前缀（均 `1.0`）、`CATEGORY_SERVICE_TYPES`（`model_3d → 3dtiles|three_model` 等）、`AUTO_JOB_BY_CATEGORY`、`CATEGORY_JOB_TYPES`、`ALL_JOB_TYPES`、`JOB_TYPE_LABELS`、`buildServiceUrl`、`StatusBadge` 全部补齐。
- [x] `DatasetsView`：六类路由识别/标题/图标/强调色（浅色 three 深紫 #6d28d9、gravity 深玫红 #be123c）、列表/搜索/状态芯片/分页/空态/竞态丢弃；新类别隐藏「去数据工坊」，保留发布图层/提交任务/查看任务/删除；详情嵌入扩展元数据，技术元数据仍默认折叠；抽屉 `min(540px, 100vw)`。
- [x] `DatasetUploadModal`：accept/提示/自动任务来自 gisMeta；`three_model` 接受 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`，`gravity_field` 接受 `.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip`；强化扩展名校验（大小写不敏感、允许 `.zip`、区分无扩展名/不支持并中文提示）；保留极简上传、名称预填、预签→PUT→createDataset、40001 直传降级、进度/失败重试/上传中禁关闭/高级折叠。
- [x] 新增 `utils/datasetMeta.ts` + `components/DatasetMetaDetails.vue`：宽容解析 camel/snake/嵌套/缺省/非法 JSON。`three_model` 展示包围盒、顶点数、三角面数、动画数（+动画列表/网格数/材质数）；`gravity_field` 展示 physical quantity、unit、网格 `width × height`、timeVarying、历元数、时间范围（+历元标签）；`data-meta-extra/field/raw/missing` 测试钩子。
- [x] `JobsView`：`three_model` → `probe` + `ingest_three_model`，`gravity_field` → `probe` + `ingest_gravity_field`；模板 `{}`；两条入库提示（安全解析/模型统计或 f32 帧+manifest、产物路径、完成后发布、`heavy`、依赖 gis-processor v1.6）；原模板/提示/引导/高级 JSON 折叠保持。
- [x] `Dashboard`：六类数据集明细（新增 Three.js 模型、重力场计数）；共 13 项 list 查询 + ping；分项失败降级包含新类别；快速开始与图层服务文案更新；四步引导/核心指标/服务连通性/骨架/重试/空态保持。

### 7.3 图层发布与 Cesium 重力场/时变场渲染

- [x] `LayerEditorView`：`model_3d` 服务类型含 `3dtiles` 与 `three_model`；`three_model` / `gravity_field` 自动带出 `Three.js 1.0` / `Gravity 1.0`；无样式 Tab/字段、不发送 `style`、不递增 `styleVersion`；严格载荷与 `buildServiceUrl`（`/models/{artifactKey}?v=` 回退 `{slug}/model.glb`；`/gravity/{slug}/manifest.json?v=`）；创建后推荐引擎并进入预览；`LayersView` 复制地址与 `3D 预览`（`?view=3d`）适配。
- [x] 新增 `components/CesiumWorkbench.vue`（由 `SceneWorkbench.vue` 复制扩展；原 terrain/3dtiles/白模点查/属性表/工具/主题回归保留；`SceneWorkbench.vue` 未改）+ `utils/gravityField.ts`：
  - manifest 宽容归一化：`schemaVersion`、`fieldType`、`quantity`/单位、`timeVarying`、`grid`（width/height/cols/rows/nx/ny + bbox）、`valueRange`、`epochs`（对象/字符串/缺省/静态场）、时间范围；帧 URL 由 manifest 推导并保留 `?v`；帧小端 Float32、北到南行优先、长度校验、NaN 无数据。
  - 2D 栅格覆盖 bbox；3D 起伏（逐网格柱体、夸张系数、>1500 单元降采样）；`RdBu/Turbo/Viridis` 色带（共用 LUT）；值域拉伸（min/max 输入、非法保护、重置）；透明度；色标图例；鼠标点查（双线性、经纬度/数值+单位/物理量/历元）；时间轴（播放/暂停、0.5×/1×/2×/4×、循环、历元滑块/前后跳转、时间标签/计数；静态场无播放器；帧缓存/防竞态/loading）；6 类错误+重试恢复；深浅主题；600×600 无溢出；`data-cesium-workbench`/`data-gravity-*` 钩子。

### 7.4 验收与证据

- **类型/构建**：`vue-tsc --noEmit` exit 0；`pnpm build` exit 0（17.33s，6017 modules）。`ThreeWorkbench` 797.65 kB（gzip 209.55）、`CesiumWorkbench` 64.18 kB、`DatasetsView` 64.72 kB、`ProcessingView` 72.39 kB、`LayerEditorView` 29.16 kB、`JobsView` 25.46 kB、`DashboardView` 21.07 kB、`ExploreView` 15.80 kB、共享 `previewEngine` 411.88 kB（gzip 122.06）、入口 `index` 116.61 kB；`Cesium` 独立异步 5,034.44 kB；三引擎组件均按需异步加载。
- **Root 集成（mock 隔离真实库；最终代码复跑）**：`v16-integration` **36/36**、0 pageerror、13 张截图 + results.log/json/build.log。覆盖：仅 WMS→推荐 OpenLayers、手动切 Three/Cesium 空态；three_model→推荐 Three.js 真实 GLB（24 顶点/12 三角/1 Spin）与 v=2 请求；gravity_field→推荐 Cesium，manifest+`frames/0000.f32`（v=2）、面板物理量/单位/网格 4×3/历元、Turbo 色带、3D 起伏 12 单元、点查 28.232 mGal @122.51006°,31.31654°、时间轴 0→2（2026-03）、图例、Three 浅色主题；LayerEditor 发布 three_model（无 style、v=1、复制 URL、切 Cesium 空态）、gravity_field（v=1、面板/图层/复制 URL、切 Three 空态）、`model_3d` 双服务、WMS 回归；JobsView 两入库模板/提示；Dashboard 六类明细；无 pageerror。
- **子任务实测**：
  - ThreeWorkbench **235/235**：GLB/外部-bin GLTF/OBJ+MTL/STL/PLY 真实加载+像素校验；动画播放/暂停/切换；自动旋转/线框/网格/坐标轴/重置/拖拽；深浅主题；404 重试/不支持格式/坏 FBX/坏 glTF/缺 bin/WebGL 降级；多模型/慢请求竞态/卸载重挂；390/360 窄屏；35 张截图 + report.txt。
  - 重力场纯函数 **32/32** + E2E **191/191**：2D 三色带/值域/非法保护/重置/透明度/图例/点查（120,30→62.5625 mGal）/3D 48 单元+夸张/loading/缓存/播放/暂停/循环开-关/历元跳转/静态场方向/宽容 manifest/多 gravity 取首/6 类错误+重试/terrain & 3dtiles 回归/浅色 2D+3D/600×600；35 张截图 + report.txt。
  - 数据管理纯函数 **116/116** + Playwright **534/534**：六类列表/竞态/分页/空态；两新详情全字段（含嵌套 snake_case、缺省、非法、processing）；上传合法/非法扩展名/预签→PUT→create/直传降级/失败重试/上传中禁关闭；既有 vector 工坊/白模/发布回归；浅色对比度阈值与强调色；390 宽无横向溢出；34 张截图 + RESULTS.md。
- **证据目录**：`logs/e2e/v16-integration/`（13 PNG + fixtures + results.log/json + build.log）、`logs/e2e/v16-datasets/`（34 PNG + RESULTS.md）、`logs/e2e/v16-three/`（screenshots/ 35 PNG + report.txt）、`logs/e2e/v16-gravity/`（35 PNG + report.txt）；临时脚本/夹具/调试图已清理；`/v16-harness` 自测台已移除。
- **真实环境/边界**：控制面用现有 V6 jar 启动于 8081（ping 3/3），5173 dev 正常；未向真实库上传/发布/提交任务；真实 `/models`、`/gravity` 与两入库 Worker 待上游 v1.6。有效 FBX 无成功样例（仅错误态，loader/mixer 已接入）；Draco/KTX2/Meshopt 未接；Three 常量 RAF + `preserveDrawingBuffer` 有持续开销；gravity 3D 为挤出柱体（非连续三角网），terrain/3dtiles+gravity 混合未单场景组合验证（原链路独立回归）；`model_3d → three_model` 需 `artifactKey` 指向可加载模型，若为 `tileset.json` 会报错；390 窄屏下 ConsoleLayout 侧栏固定 236px 属既有布局限制（页面无横向溢出、抽屉可用）。

## 8. v1.7：五类资产收敛、公开浏览优化与工作台 overview 单请求（2026-12-22）

> 触发：控制面 V7（`V7__merge_three_model_into_model_3d.sql`）将 `three_model` 资产并入 `model_3d`，并新增 `GET /api/v1/admin/overview` 工作台聚合接口。本轮按 `docs/TASKS.md` v1.7 完成前端全部内容；后端业务代码、地图服务与处理器未改；验收时重建控制面 jar 以应用 V1–V7 并重启 8081。

### 8.1 五类资产收敛与 model_3d 合并

- [x] **核心类型与元数据（`types/domain.ts`、`utils/gisMeta.ts`）**：`AssetCategory` 收敛为五类（`vector | imagery | terrain | model_3d | gravity_field`）；`ServiceType` 保留 `3dtiles`/`three_model`/`gravity_field`；`JobType` 保留 `ingest_three_model`/`ingest_gravity_field`。`CATEGORY_LABELS`、`DATASET_CATEGORY_PAGES`、`DATASET_CATEGORY_PAGE_LIST` 移除独立 `three_model` 页面；`model_3d` 文案/`fileHint`/`fileAccept` 覆盖 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip/.3ds`；`CATEGORY_SERVICE_TYPES.model_3d` 保留 `3dtiles`+`three_model`；`CATEGORY_JOB_TYPES.model_3d` 含 `probe`/`package_3dtiles`/`convert_model_3d`/`ingest_three_model`；`JOB_DATASET_CATEGORY.ingest_three_model='model_3d'`；`AUTO_JOB_BY_CATEGORY` 对 `model_3d` 改为 `model3dAutoJobType(fileNameOrKey)`（`.glb/.gltf/.obj/.fbx/.stl/.ply`→`ingest_three_model`，其余含 `.zip/.3ds`→`package_3dtiles`）；重力资产/服务/任务标签统一为「重力数据」。
- [x] **路由兼容**：移除 `/datasets/three_model` 页面路由；旧书签 `/datasets/three_model` 重定向至 `/datasets/model_3d` 并保留 query/hash；`/datasets` 仍重定向 `/datasets/vector`。
- [x] **DatasetsView / DatasetUploadModal / StatusBadge**：五类页面与侧栏菜单；`model_3d` 上传入口接受 8 类后缀并有中文类型校验；上传提示说明后缀分流规则，选中文件时按文件名推断并显示预计任务（`data-upload-auto-job`），无文件时不误报固定任务；`StatusBadge` 无 `three_model` 资产类别，`three_model` 服务仍显示 `Three.js 1.0`，`gravity_field` 类别显示「重力数据」。
- [x] **详情抽屉自适应（`DatasetMetaDetails` + `datasetMeta` 纯函数）**：`model_3d` 不再按旧类别分支，而按 `metaJson` 内容判定：
  - 单体模型（`kind=three_model`，或存在顶点/三角面/动画/`bbox` 等统计；`data-meta-model-kind="single_model"`、`data-meta-grid="three_model"`）：包围盒、顶点数、三角面数、动画数、网格数、材质数、动画列表。
  - 3D Tiles（`kind=model_3d`，或 `tileCount`/`tilesetKey`/`packagingMode`/`geometricError`/`fileCount` 等强信号；`data-meta-model-kind="tiles"`、`data-meta-grid="model_3d_tiles"`）：瓦片数、文件数、模型文件数、总大小、几何误差、资源版本、打包模式、文件格式 chips、瓦片集键、定位方式、警告；`extrude_3dtiles` / `convert_model_3d→3dtiles` 同时带顶点统计时优先判定为 3D Tiles。
  - 缺省/空/非法 `metaJson` 仅显示空态/提示，不抛异常；`gravity_field` 仍展示物理量/单位/网格/历元，标题为「重力数据元数据」。
- [x] **JobsView**：`model_3d` 数据集推荐 `probe`/`package_3dtiles`/`convert_model_3d`/`ingest_three_model`；`ingest_three_model` 指引改为「model_3d 单体模型数据集（按 rawKey 后缀分流）」，完成后到「三维模型数据集」查看「单体模型元数据」并发布 `three_model` 1.0；`ingest_gravity_field` 文案统一为「重力数据入库」/「重力数据集」。

### 8.2 公开图层浏览 /explore 优化

- [x] **首屏自动 fit（`ExploreView` + `MapWorkbench`）**：计算当前可见图层有效 bbox 联合；可见图层均无有效 bbox 时回退第一个有效 bbox（含中心点回退）。新增 `initialBbox` prop 与 `ensureInitialFit`/`refreshViewport`，在目录、三引擎栏与容器布局稳定后只执行一次；覆盖图层晚到、默认引擎为 Cesium/Three 时地图隐藏、切回 OpenLayers 后补做、无 bbox/无效/乱序/全球 bbox、仅中心点等边界；之后显隐/透明度变化不重 fit，手动定位与「缩放适配」保持。
- [x] **三引擎切换栏**：按钮直接显示各自可用图层数 `OpenLayers (n)` / `Cesium (n)` / `Three.js (n)`（OL=`wms_wmts|wfs|mvt`；Cesium=`terrain|3dtiles|gravity_field`；Three=`three_model`；`data-engine-count`）；移除右侧状态字样与长提示（提示仅保留在 `title`），保留 `data-preview-engine`/`data-active-engine`/`data-recommended-engine`/`data-engine-recommendation`/`aria-pressed` 与「智能推荐：…」；≥768px 单行，实测 980/1024/1140 不折行不溢出。
- [x] **白色主题「智能推荐」徽标**：`.gis-engine-recommend` / `html.light [data-engine-recommendation][class]` 使用 `#155e75` 文字、`#0e7490` 实色边框、浅青底；实测合成对比度 Explore 6.61:1、LayerEditor 6.12:1；深色仍为 `#a5f3fc` 高亮（约 13.5:1）。
- [x] **Cesium / Three.js 空态切回 OpenLayers**：空态卡片新增 `.gis-switch-openlayers-btn`「切回 OpenLayers」（`data-switch-openlayers`）；Explore 传 `show-switch-open-layers` 并处理 `@switch-open-layers`；LayerEditor 默认 `false` 不出现无处理函数的按钮；点击后 `data-active-engine=openlayers`、地图恢复且不重置首屏 fit。
- [x] **文案与回归**：`ExploreView` 类别顺序移除 `three_model`；Cesium 重力面板/错误/加载/点查/时间轴/空态等文案统一为「重力数据」，组件内无「重力场」「时变场」；WMS/WFS/MVT、Cesium gravity、Three.js 模型加载/手动引擎切换保持。

### 8.3 工作台概览改接 overview

- [x] **API 客户端（新增 `src/api/overview.ts`）**：`fetchOverview()` 单次 `GET /api/v1/admin/overview`；`normalizeOverview()` 逐分区容错（缺失/非对象→null；计数非数字→null；负值归 0；进度钳制 0–100；坏行过滤；非空但全部损坏的 `recentJobs`→null 而非空态），永不抛异常；导出 `OverviewCategory`/`AdminOverview`/`OverviewSnapshot` 等类型。
- [x] **DashboardView**：删除 `listDatasets`/`listJobs`/`listLayers` 导入与 13 路并发请求；挂载仅 `/auth/me` + `/admin/overview` + `/ping`。指标使用 `datasets.total/ready/processing/failed/byCategory`（矢量、影像、地形、3D 模型、重力数据；3D 模型注明含 3D Tiles 与单体模型）、`jobs.active/failed`、`layers.total/publicCount`、`recentJobs`；保留四步引导、建议下一步、服务连通性、骨架屏、刷新、空态、失败/重试与逐分区降级（“—”、告警列出分区）；`seq` 防竞态。概览/发布说明统一为五类资产与「重力数据」。

### 8.4 控制台导航与细节优化

- [x] **ConsoleLayout**：重力数据使用 `PlanetOutline` 星球图标，与重力数据集页头、详情抽屉统一；图标固定青蓝色（深色 `#67e8f9` / 浅色 `#0e7490`），不使用红色图标/红色强调；任务中心仍 `PulseOutline`。侧栏顺序 `工作台概览 → 数据集管理 → 数据工坊 → 任务中心 → 图层与样式 → API Key 管理 → divider → 公开图层浏览`；移除顶栏 `// {{ route.name }}`；`matchMedia('(max-width: 1024px)')` 窄屏自动折叠、变宽自动恢复、同断点区间内允许手动切换；响应式页头隐藏低频块；实测 390 页面无横向溢出。按验收反馈，最终由侧栏 `PlanetOutline`/页头 `PulseOutline` 混用及中间 `EarthOutline` 方案统一为两侧 `PlanetOutline` 青蓝图标。
- [x] **LoginView**：副标题更新为「矢量 · 影像 · 地形 · 三维模型 · 重力数据与 OGC 服务编排平台」。
- [x] **LayerEditorView**：未选择数据集时默认 `allowedServiceTypes` 补全 7 类（含 `three_model`、`gravity_field`）；选定数据集后仍按 `CATEGORY_SERVICE_TYPES` 限定（`model_3d→3dtiles|three_model`、`gravity_field→gravity_field`、清空后回退）；旧重力文案改为「重力数据」；「智能推荐」徽标显式 1px 实色边框与高对比文字；390 页头换行不溢出。

### 8.5 验收与证据

- **类型/构建**：`vue-tsc --noEmit` exit 0；`vite build` exit 0（14.35s；仅既有大 chunk 警告）。产物 chunk：`DatasetsView` 78.96 kB、`DashboardView` 22.49 kB、`JobsView` 27.95 kB、`ExploreView` 16.65 kB、`LayerEditorView` 29.37 kB、`ThreeWorkbench` 798.06 kB、`CesiumWorkbench` 64.86 kB、`Cesium` 独立异步 5,034.44 kB、入口 `index` 116.11 kB。日志 `logs/e2e/v17-integration/build.log`。
- **Root 集成验收（最终代码复跑，生产构建 `vite preview` 隔离 dev watcher）**：`v17-integration` **91/91**（dashboard 16、navigation 19、datasets 23、explore 19、layer-editor 6、real-backend 8），无 pageerror、无未处理 API；新增重力数据图标断言：侧栏/页头/抽屉均为 `PlanetOutline`（同路径、异于栅格地形与任务中心），深浅主题图标均为青蓝底/青蓝标而非红色。证据 `logs/e2e/v17-integration/`（22 张 PNG + `results.log`/`results.json` + `static-audit.log` + `build.log`）。
  - Dashboard：overview 单请求且零 list 请求；五类/任务/图层/最近任务正确；刷新仅再请求 overview；失败时全 `—`+告警+重试恢复；分区畸形仅降级受影响项。
  - Explore：两区域 WMS 首屏按联合 bbox fit（z=5、x=24–27），无 bbox 回退有效图层（z=7、x=102–107）；980/1024/1140 三栏单行；浅色徽标对比度 6.61:1；Cesium/Three 空态切回 OpenLayers；混合 1/1/1 计数与 Cesium 优先推荐。
  - Datasets/Jobs：model_3d 页、3D Tiles/单体详情自适应、8 后缀 accept、.3ds→`package_3dtiles`、.glb→`ingest_three_model`、.txt 拒绝、旧路由重定向、重力元数据、Jobs 算子/指引。
  - 真实后端：重建 jar 后启动 8081（V7 迁移成功、`/ping` 3/3）；真实 Dashboard 单请求与指标一致（6/6 数据集）；真实 `/datasets/model_3d`、`/explore`（3 个真实公开 WMS→`OpenLayers (3)`/`Cesium (0)`/`Three.js (0)`、首屏 fit）、LayerEditor 绑定真实 layer 36 可用；未向真实库写入/上传/发布/提交任务。
- **子任务实测**：asset-core 42/42（生产预览包，含 701–710 单体/3D Tiles/嵌套/缺省/非法、legacy kind、probe 单模型、上传链路、Jobs）；navigation 69/69（侧栏宽度矩阵/菜单顺序/图标差异/手动展开与跨断点、9 路由 390 无溢出、LayerEditor 7 默认/类别限定/版本、浅色徽标 6.12:1）；dashboard 8 场景 88 断言（含失败/部分畸形/竞态）；explore 覆盖 980/1024/1140/768/900/1280 深浅主题、隐藏首屏补 fit、仅中心/全球/乱序/无效 bbox、空态键盘可达、WMS/WFS/MVT/gravity/Three 回归（预期 404 仅为故意错误态）。
- **遗留/说明**：① `.3ds` 前端按 TASKS 接受并提示分流，但当前控制面 `STANDALONE_MODEL_EXTENSIONS` 不含 `.3ds`（会走 `package_3dtiles`），而该 Worker 仅接受 `.zip/.glb/.gltf`，`.3ds` 实际入库需上游补齐；② `AUTO_JOB_BY_CATEGORY` 现为 `Partial` 且无 `model_3d` 项，model_3d 走 `model3dAutoJobType`；③ 服务版本前缀仍为 `Gravity 1.0`（协议标签保持，中文标签统一「重力数据」）；④ 真实库无 ready `model_3d`/`gravity_field` 数据集，相关详情/上传/Jobs 用 mock 验收；⑤ 本轮未改后端业务、地图服务与处理器。

## 9. v1.12：逻辑文件夹管理（数据集与图层共用目录树）（2026-12-24）

> 触发：控制面 V9 已落地逻辑文件夹管理（`/api/v1/admin/folders`，`scope=dataset|layer` 隔离；契约见主文档 **3.8**）。本轮完成前端全部内容，未改后端业务、地图服务与处理器。

### 9.1 API 与类型层

- [x] `src/types/domain.ts`：新增 `FolderScope`、`GisFolderView`、`GisFolderTreeNodeView`、`GisFolderTreeResponse`；`GisDataset` / `GisLayer` 增加 `folderId?`、`folderName?`；`CreateDatasetRequest` / `SaveLayerRequest` 增加 `folderId?`。
- [x] 新增 `src/api/folders.ts`：`fetchFolderTree(scope)`、`createFolder`、`updateFolder`、`deleteFolder`；删除可按需传 `silentError`，供调用方自行展示后端 `40901` 文案。
- [x] `src/api/datasets.ts`：列表查询增加 `folderId?`、`includeSubfolders?`，新增 `fetchDatasets` 别名；新增 `updateDataset`（`PATCH /datasets/{id}`）、`moveDatasets`（`POST /datasets/move`）；`createDataset` / `uploadDataset` 支持 `folderId`（上传为 multipart 字段）。
- [x] `src/api/layers.ts`：列表查询增加 `folderId?`、`includeSubfolders?`，新增 `fetchLayers` 别名与 `moveLayers`（`POST /layers/move`）；`SaveLayerRequest.folderId` 经 `createLayer` / `updateLayer` 传递。
- [x] 新增 `src/utils/folders.ts`：目录树扁平化、路径/子树查询、目标选项生成（移动文件夹时排除自身及子孙）、面包屑/路径标签等纯函数。

### 9.2 通用目录组件与数据集管理

- [x] 新增 `FolderTreePanel.vue` + `FolderTreeItem.vue`：支持 `scope: 'dataset' | 'layer'`；固定「全部」「未分类」入口、多级树（`totalItemCount` 角标、展开/收起、当前项高亮）、根目录新建与节点菜单（新建子文件夹/重命名/移动到…/删除）。
- [x] 新增 `FolderMoveModal.vue`：目标文件夹搜索下拉（完整路径、根目录/未分类选项）；移动文件夹时排除自身及子孙；批量移动默认根目录，确认后按 `folderId`（根为 `null`）提交。
- [x] 非空删除：删除前不预判；后端 `409/40901` 时以「无法删除文件夹」弹窗原样展示后端 message（含子文件夹/数据集/图层场景），不误删节点、不弹成功 toast；成功删除当前选中目录后回退「全部」。
- [x] `DatasetsView.vue`：改为左侧目录树 + 右侧列表（`xl` 两栏 274px + 列表，窄屏单栏）；列表请求传 `folderId`（`0` 显式传未分类，不误丢）与 `includeSubfolders`；面包屑可点击切换；「包含子目录」默认关闭、仅具体文件夹可用、切目录复位；表格勾选后「批量移动到文件夹」（含移回根目录/未分类、整页移空回退有效页）；新增「所属目录」列与详情「所属文件夹」；空态/加载/错误重试/请求竞态处理；上传弹窗展示归属并带入当前选中 `folderId`（全部/未分类不传）。
- [x] `DatasetUploadModal.vue`：新增 `folderId` / `folderName` 入参；预签名登记 JSON 带 `folderId`；后端直传 / `local` 降级 multipart 均携带 `folderId`；归属文案随当前目录变化。
- [x] `GeologyWizardView.vue`：数据集页「钻孔建模」入口带入当前 `folderId`，上传分支透传到 `uploadDataset`（保持原探测/建模链路）。

### 9.3 图层发布管理与图层编辑

- [x] `LayersView.vue`：同款「左侧目录树 + 右侧列表」（`xl` 两栏 280px + 列表）；列表 `folderId`/`includeSubfolders`、面包屑、默认关闭且按目录复位的「包含子目录」开关；表格勾选批量移动（`POST /layers/move`，含根目录 `folderId=null`）；新增「所属目录」列；新建图层在当前选中具体文件夹时跳转 `/layers/new?folderId=...`；目录变更/删除图层后刷新树计数，当前目录不存在时回退「全部」。
- [x] `LayerEditorView.vue`：基础配置新增「所属文件夹」可搜索下拉（`fetchFolderTree('layer')`，未分类 + 完整路径，编辑回显，加载失败不阻塞保存并保留当前选择）；新建读取 `?folderId=` 带入默认值；创建/更新载荷带 `folderId`（更新时 `0` 移回未分类，避免传 `null` 仍保留原目录的后端语义）；创建/更新成功后同步返回的 `folderId`。

### 9.4 验收与证据

- **类型/构建**：`vue-tsc --noEmit` exit 0；`corepack pnpm build` exit 0（约 17–20s，仅既有大 chunk 提示；日志 `logs/e2e/v112-folders/build.log`）。
- **API 契约核对（真实后端 V9，27/27）**：路径/参数/请求体、scope 隔离、`folderId=0`、`includeSubfolders`、批量移动 `folderId` 省略/null/0、非空/重名/环路/深度/作用域 `40901`/`40001` 语义、上传 multipart `folderId`、图层 `PUT` 改 `folderId=0` 等与后端源码及实测一致；证据 `api-contract-checks.cjs`、`api-checks.log`、`api-checks-report.json`。
- **数据集页 UI（真实后端，17/17，20 张截图）**：目录树固定入口计数、多级新建、重名 `40901` 回显、重命名、移动文件夹（root→dest→根目录，层级/面包屑更新）、非空删除 `40901` 弹窗、空目录删除回退；面包屑三级可点击、`includeSubfolders` 默认关/开启/切目录复位/全部与未分类禁用；批量移动载荷（dest `folderId` / 根 `null`）；上传预签名路径 `folderId` 与 local 降级 multipart `folderId`、全部目录不传；1440/1280 两栏、1024/390 单栏无横向溢出、暗/浅色主题；无 console/pageerror/HTTP 异常、无真实资产误写。证据 `ui-datasets.log`、`ui-datasets-report.json`、`shots/datasets-*.png`。
- **图层页 + 编辑器 UI（真实后端，17/17，20 张截图）**：同等目录树/面包屑/开关/重命名/移动/`40901` 能力；批量移动 `{"ids":[58],"folderId":80}` 与根 `null`；真实创建临时图层（`POST /layers` 载荷 `folderId`）并 3 次 `PUT` 修改目录（目标目录/未分类/移入 root），真实 GET 回读一致；列表回显所属目录；删除含图层目录 `40901` 提示；清理后真实计数恢复；固定操作列铺不透明底色（选中/悬停无透字）；布局与主题断言通过。证据 `ui-layers.log`、`ui-layers-report.json`、`shots/layers-*.png`。
- **纯函数**：目录树扁平化/路径/子树排除/选项/面包屑/未分类与缺失目录回退 9/9。
- **真实环境与清理**：控制面 V9 运行于 8081、5173 dev 正常；验证期间仅在真实库创建名称带 `__e2e_tmp_` 前缀的临时文件夹与 1 个临时图层并在结束前全部删除，基线恢复为数据集 `13/13`、图层 `12/12`、两 scope 目录树为空；复跑说明见 `logs/e2e/v112-folders/README.md`。
- **备注**：数据集/图层目录 `POST`/`PATCH` 返回的计数恒为 0，前端不以此更新树，变更后均重拉 tree；根目录移动统一用 `moveToRoot:true`（文件夹）/`folderId:null`（批量数据集与图层）/`folderId:0`（图层 PUT）。外部 Google Fonts 在本机网络的 `ERR_ABORTED` 属既有外部资源请求，与功能及控制台业务错误无关。

## 10. API Key 按服务与逻辑文件夹授权（契约 v1.13，2026-12-24）

> 触发：控制面 V10 已落地 `GET /api/v1/admin/api-keys/service-tree`、`GET /{id}`、`PUT /{id}` 及 `allLayers` / `layerIds` / `folderIds` / `authorizedLayerCount`（契约见主文档 **3.5**）。本轮完成 TASKS 原 v1.10 待办的全部前端内容，并同步更新契约文档；后端业务、地图服务与处理器未改。

### 10.1 类型、接口封装与授权选择纯函数

- [x] `src/types/domain.ts`：`GisApiKey` 增加 `allLayers`、`layerIds`、`folderIds`、`authorizedLayerCount`、`updatedAt?`；`CreateApiKeyRequest` / 新增 `UpdateApiKeyRequest` 增加 `allLayers`、`layerIds`、`folderIds`；`CreateApiKeyResponse` 同步返回三项授权字段；新增 `ApiKeyServiceItem`、`ApiKeyServiceFolderNode`、`ApiKeyServiceTreeResponse`。
- [x] `src/api/apiKeys.ts`：新增 `getApiKeyServiceTree`（`GET /api/v1/admin/api-keys/service-tree`，支持 `silentError` 供页面自行展示错误）、`getApiKey`（`GET /{id}`）、`updateApiKey`（`PUT /{id}`）；`listApiKeys` / 详情 / 更新统一归一化授权字段（数组去重、缺失字段按旧控制面回退为「全部服务」）；`createApiKey` 兼容补齐响应字段。
- [x] 新增 `src/utils/apiKeyScope.ts`：授权树索引与纯函数——`normalizeScopeSelection`（剔除失效 ID、丢弃被上级文件夹覆盖的冗余子项、排序去重）、`countEffectiveScopeLayers`（文件夹按子树展开并去重计数）、`countAllScopeLayers`、`flattenScopeRows`（层级展开、覆盖/锁定/半选状态、折叠）、`toggleScopeFolder` / `toggleScopeLayer`（勾选文件夹替换其下显式子项；被覆盖项不可单独改）。

### 10.2 授权树组件与签发/编辑弹窗

- [x] 新增 `src/components/ApiKeyScopeTree.vue`：带复选框的已发布服务目录树；逻辑文件夹（含空目录）与直属/未分类服务均可勾选；勾选文件夹后全部子孙锁定为选中，取消后释放；部分选择显示半选；文件夹角标显示子树服务数；支持逐级折叠/展开、加载/空/错误重试状态；显示服务类型、停用标记、未分类分组；深浅主题变量与 390 窄屏适配；提供 `data-scope-folder` / `data-scope-layer` / `data-scope-uncategorized` 等稳定验收钩子；采用分组 + 原生复选框/按钮语义（不声明不完整的 ARIA tree），覆盖项补充可见/读屏说明，保存中禁用清空/折叠/重试。
- [x] `src/views/ApiKeysView.vue`：
  - 签发与编辑共用弹窗：名称、作用域、过期时间、授权服务范围；新密钥默认「指定服务/文件夹」；支持切换「全部服务」；指定模式至少勾选一项（仅勾选空文件夹也允许，摘要显示「已选 N 个文件夹」）；「清空已选」。
  - 编辑弹窗进入即调用 `GET /{id}` 与 `service-tree` 回显（名称/作用域/过期时间/模式/文件夹/半选锁定状态）；加载期间不展示表单，详情失败显示错误 + 重试并禁用保存；文件目录失败时提示 + 重试，指定模式禁用保存，切「全部服务」仍可保存；保存后关闭弹窗并刷新列表。
  - 列表新增「已授权服务数」列：`allLayers` 显示「全部」，否则显示 `${authorizedLayerCount} 项`；操作列新增「编辑权限」；已吊销密钥的编辑按钮禁用且点击不打开弹窗；调整列宽/横向滚动使 1440 下八列完整显示。
  - 接入指引抽屉新增可见说明与「查看密钥已授权的服务（open/layers）」折叠项：`GET /api/v1/open/layers` 仅返回已授权服务、`folderId` / `includeSubfolders` 筛选、有效但未授权的 403 与 curl 示例；签发成功明文弹窗补充授权范围摘要。
  - 清理旧逻辑：签发默认指定模式、`allLayers=true` 时提交空 `layerIds`/`folderIds`；服务目录请求/详情请求使用序号防竞态。
- [x] `src/config/pageGuides.ts`：更新 API Key 页三步指引文案，补充授权范围、编辑权限与已授权服务查看说明。

### 10.3 文档

- [x] `docs/前端开发任务与接口契约.md` 升至 **v1.13**：3.4 补充 `/api/v1/open/layers` 的匿名/`X-API-Key` 过滤、`folderId`/`includeSubfolders` 与 401/403 语义；3.5 重写 API Key 管理契约（service-tree、详情、POST/PUT 请求体、视图/树接口结构、全部/指定/文件夹覆盖/空文件夹/计数去重语义、前端约定）。
- [x] `docs/TASKS.md`：用户预先加入的 v1.10 待办已销项并移除（工作区文件回到 HEAD 的 v1.9/v1.8 编号与内容，故相对 HEAD 无 diff）；`docs/archive/2026-12-completed.md` 归档本节。

### 10.4 验收与证据

- **类型/构建**：最终 `corepack pnpm build` exit 0（22.61s，`logs/e2e/v113-apikeys/build.log`）；`ApiKeysView` 36.21 kB / gzip 12.07 kB，样式 7.89 kB / gzip 1.70 kB；仅既有大 chunk 提示。
- **授权选择纯函数 32/32**（`scope-unit.ts`）：空/失效/重复归一化、文件夹子树计数、折叠、已选父级覆盖锁定、半选、文件夹替换子项、空文件夹、未知 ID、取消选择。
- **真实后端接口契约 20/20**（`api-contract-checks.cjs`，控制面 V10，8081）：
  - 列表/`service-tree` 字段与嵌套校验（folder→layers/children、未分类、`totalLayerCount`）。
  - 临时文件夹 root/child/empty + 临时图层 l1(root)/l2(child)/l3(child)；`POST` 指定 `layerIds`、`allLayers=true` 忽略并归空 ids；`GET` 详情、`PUT` 修改名称/作用域/过期时间/服务授权；列表同步；`PUT` 改为全部服务。
  - `/open/layers` 携带 `X-API-Key` 仅返回已授权启用服务；`folderId=root` 含子(l1+l2)、`includeSubfolders=false` 仅 l1、`folderId=child` 仅 l2、`folderId=empty` 空、`folderId=0` 空。
  - 文件夹覆盖后续新增：密钥创建后再新增 l3 → 覆盖数 2→3、`open/layers` 同时包含 l3；删除 l3 后回落 3→2；空文件夹授权 count=0。
  - 校验：指定模式空选择 400/40001；不存在 `layerId` 400/40001；不存在 `folderId` 404/40401；无效/已吊销密钥请求 `open/layers` 401；已吊销密钥 `PUT` 409/40901。
  - 清理：临时图层/文件夹全部删除、临时密钥按前缀精确删除，无残留（结束时真实基线：API Key 仅 `Qgis` 1 个、图层 12 个、图层文件夹 0 个）。
- **浏览器 UI 验收 20/20**（`ui-apikeys-acceptance.cjs`，真实后端 + 局部 mock，20 张截图 `logs/e2e/v113-apikeys/shots/apikeys-*.png`）：
  - 真实流程：列表授权数（全部/3 项）；接入指引说明与示例；签发弹窗默认指定模式、树层级/子树计数/未分类/空目录；名称为空与未选择校验；root 勾选覆盖子孙并锁定、取消释放、child 半选、再点 root 替换子项、u1 独立勾选、折叠展开；POST 载荷 `folderIds=[root]` / `layerIds=[u1]`、明文弹窗与授权摘要、列表 3 项、真实详情与 `open/layers` 一致。
  - 编辑：`GET` 详情 + `service-tree` 回显（名称/空日期/选中与锁定/半选/摘要），切换全部↔指定保留选择；修改名称、追加 `tiles:read`、日期 `2026-12-31 23:59:59`（PUT `2026-12-31T15:59:59.000Z`）、改为 `folderIds=[child]` + `layerIds=[u1,u2]`，PUT 载荷/列表/详情/`open/layers` 全部一致。
  - 错误与恢复：详情 500 → 错误态/表单隐藏/保存禁用/重试恢复完整回显；改为全部服务 → PUT `allLayers=true` + ids `[]`、列表「全部」；吊销 → 行「已吊销」、编辑按钮禁用、强制点击不弹窗、后端 `revoked=true`；真实流程未预期 console/page/http/requestfailed 均为 0（仅 favicon 与故意 mock 的详情 500 被过滤）。
  - Mock 边界：`service-tree` 500 → 错误态、指定模式保存禁用、全部模式可保存、重试恢复；POST 40001 → 弹窗/名称/选择保留、内联错误、无明文弹窗、不新增密钥；空服务树 → 空态、可切全部服务；mock 页仅预期 500/400 被过滤，其余异常 0。
  - 主题/响应式：浅色 1440 列表与弹窗可读、无页面横向溢出、表单无外层滚动（717/717）；浅色 390 列表/弹窗/树无页面横向溢出，弹窗 374px 在视口内。
- **说明/边界**：`/open/layers` 的有效密钥未授权 403 属网关行为，本机直连控制面未启动网关验证，已写入指引与契约；后端不存在的文件夹实际返回 404/40401（已按实测记录）。临时资源验收期间与其它并发验证隔离：按名称前缀清理，动态读取 `service-tree` 总数，未硬编码；测试完成后基线已恢复。证据与复跑说明见 `logs/e2e/v113-apikeys/README.md`（该目录被 `.gitignore` 忽略，不提交）。

## 11. v1.14：移除公开地图门户，改造控制台内置「图层预览」并重设计左侧栏（2026-12-26）

> 触发：控制面 `b73d291` 新增 `GET /api/v1/admin/layers/preview`（Bearer）并下发 `docs/TASKS.md` 的 v1.14 与 0.1 待办。本轮完成前端全部内容及鉴权/双视角工作台改造；未改后端业务、地图服务或处理器。

### 11.1 路由、侧栏与联动入口

- [x] **路由**（`src/router/index.ts`）：移除匿名 `/explore` 路由；`/explore` 改为顶层重定向至 `/layers/preview`（保留 query/hash、无 `public` meta，未登录仍被登录守卫拦截至 `/login?redirect=...`）；`ConsoleLayout` 子路由新增 `layers/preview`（`name: 'layer-preview'`、`meta.title: '图层预览'`，置于 `layers/new` 与 `layers/:id` 之前）。
- [x] **侧栏重组**（`src/layouts/ConsoleLayout.vue`）：移除旧「图层浏览」独立菜单、底部分割线与 `window.open('/explore', '_blank')`；原「图层与样式」升级为父级菜单组「图层服务」（`key: '/layers-group'`），子菜单为「图层与样式」（`/layers`）与「图层预览」（`/layers/preview`）；`expandedKeys` 默认包含 `/layers-group`，进入 `/layers*` 自动展开；`activeKey` 精确匹配预览页，其余 `/layers*` 归「图层与样式」；父级点击不跳转；`data-tour` 改为 `menu-layers-group` / `menu-layers` / `menu-layer-preview`。
- [x] **满高内容区**：预览路由下 `NLayoutContent` 使用 `padding: 0; height: 100%; min-height: 0; overflow: hidden`，内层与 `.gis-route-stage` 加 `h-full`；其它页面保持原 padding；实测 1920×1080 页面 `top=62`、高 `1018`、无外层滚动。
- [x] **Dashboard**（`src/views/DashboardView.vue`）：第 04 步改为「图层预览」并控制台内跳转 `/layers/preview`，移除 `external` / `target="_blank"` / `OpenOutline` / `stepLinkAttrs`；样式类改为 `.dash-step--preview`；引导文案去掉「公开图层/地图预览/新窗口」；指标「公开图层」改为「公开服务」。
- [x] **LayersView**（`src/views/LayersView.vue`）：顶部新增「图层预览」入口（`data-layer-preview-entry`、`data-tour="layers-preview"`）；启用行新增「预览」按钮（`data-layer-preview=<id>`）→ `/layers/preview?layer=<id>`；操作列 380px、`scroll-x=1500`，实测按钮不换行。
- [x] **页面指引**（`src/config/pageGuides.ts`、`src/composables/usePageGuide.ts`）：`GuideId` 仅保留 `console`，移除 `EXPLORE_GUIDE_STEPS` 与 explore 持久化前缀；全局 `console-preview` 指向 `menu-layer-preview` 并展开 `/layers-group`；新增 `CONSOLE_PAGE_GUIDE_MAP['layer-preview']` 4 步（目录与筛选 / 三引擎与其他引擎图层 / 已叠加管理 / 行内定位、复制与更多）；`resolveConsolePageGuideKey` 先判 `/layers/preview`；`layers` 指引补充预览入口说明。预览页不挂载独立 `PageGuideTour`，统一由顶栏「页面指引」触发。

### 11.2 类型与接口层

- [x] `src/types/domain.ts`：新增 `GisLayerPreview`（含 `category`、`serviceType`、`serviceVersion`、`visibility`、`enabled`、`bbox`、`centerLng/Lat/Alt`、`styleVersion`、`styleJson`、`minZoom/maxZoom`、`serviceUrl`、`supportedEngines`、`folderId/folderName`）；删除已无引用的 `OpenGisLayer`。
- [x] `src/api/layers.ts`：新增 `PreviewLayerListQuery` 与 `listPreviewLayers(params?)` → `GET /api/v1/admin/layers/preview`，走统一 `http` 自动携带 Bearer；`folderId: 0` 原样保留；支持可选 `silentError` 供页面自行展示错误。
- [x] 移除 `src/api/openGis.ts`、`src/views/ExploreView.vue`（确认无引用）；控制台不再调用 `/api/v1/open/layers` 或 `/api/v1/admin/layers/{id}` 详情补齐。

### 11.3 图层预览双视角紧凑工作台（`src/views/LayerPreviewView.vue` + `src/utils/layerPreview.ts`）

- [x] **双 Tab**：顶部「图层目录」/「已叠加 (N)」；`N` 为当前引擎已入栈（含暂隐）图层数；`role=tablist/tab`、`aria-selected`；「已叠加」空态承接引导文案（标题/说明/「去图层目录」按钮），画布不再出现旧灰色引导条。
- [x] **紧凑筛选条**：仅保留搜索框（名称/标识）与筛选行；`NTreeSelect` 目录树下拉（占位「全部目录」、支持「未分类」与多级目录、可清空；无自定义目录时自动隐藏）+「按数据类型分组 / 按目录树」分段视图切换；无任何公开/私有筛选控件。旧的固定「数据集目录（全部/未分类）」面板已删除。
- [x] **单行高密度条目**：36px/行；默认仅 4 要素：复选框 + 资产类型色标（矢量青/栅格琥珀/地形翠绿/三维靛蓝/重力玫红/地质橙）+ 图层名称 + 极简协议标签（WMS/WFS/MVT/Terrain/3DTiles/Model/Gravity/Geology）；私有图层仅补小锁（`title="私有图层"`），不展示公开/私有文字标签；slug、样式版本、常驻图标全部移除。
- [x] **Hover / 键盘渐进披露**：行悬停或 `focus-within` 时右侧淡出协议区、淡入「定位」「复制地址」「更多」；定位在 Three.js 或无 bbox 时禁用并说明；复制写入 `toAbsoluteUrl(serviceUrl)` 并 toast；更多气泡展示 标识 slug、版本 `vN`、协议版本与「去编辑样式」→ `/layers/{id}`；气泡开启时保持动作可见。
- [x] **分组与统计一致**：按数据类型分组使用 矢量数据 / 栅格数据 / 地形数据 / 三维模型 / 重力数据 / 地质模型；目录视图按图层逻辑文件夹分组（含路径/缩进、未分类沉底，缺失目录时回退按 `folderId/folderName`）；分组可折叠；分组计数之和恒等于顶部 `data-preview-stats` 的「当前引擎可用 X」，Y 为当前筛选范围总数（含其它引擎图层）；三引擎按钮计数基于同一筛选范围交叉计数（`countPreviewEngineLayers`）。实测初始 `10 / 12`、搜索「北京」`6 / 7`、子目录 `0 / 1` / `1 / 1`、父目录 `2 / 3`、24 层 mock `24 / 24`。
- [x] **当前引擎过滤 + 其他引擎折叠**：主列表只展示当前引擎支持图层；不支持的图层沉底收入「其他引擎图层 (N)」折叠区（默认折叠），展开后每条显示资产色标、名称、锁、协议及「切至 OpenLayers / Cesium / Three.js」按钮；一键切换目标引擎、清空该引擎原栈、选中并滚动到目标行、可定位时自动定位（Three.js 跳过地理定位）；即使当前引擎主列表为 0（如目录筛选后仅剩 MVT），其他引擎区仍展示且可跳转。
- [x] **「已叠加 (N)」管理**：仅列当前引擎入栈图层；支持 HTML5 拖拽排序（行手柄/空白处起拖，名称按钮不误触；首行最上层，传给工作台时反转为底→顶）；点击行名区展开内联透明度滑块（0–1，步进 5%，实时同步 workbench `opacity`）；显隐开关（眼睛，隐藏后保留在栈中并记录 `visible=false`，目录复选框保持勾选）；定位；移出画布；顶部「一键清空」。
- [x] **侧栏收起与调宽**：右上角「收起侧栏」；收起后地图左上角浮动胶囊「图层 (N)」（N 为当前引擎可用数），点击恢复；右边缘拖拽调宽（默认 360、范围 300–520、键盘 ←/→/Home/End、宽度持久化 `gis_preview_sidebar_width_v1`）；收起态隐藏调宽手柄；窄屏（≤720px）侧栏覆盖画布、不再把地图挤成 0 宽；≥1080p 单屏可见 20 行（24 层 mock，要求 16+）。
- [x] **三引擎与状态**：默认引擎按 `recommendedEngineForLayers`（本机数据为 Cesium），可手动切换；每引擎独立栈/显隐；Cesium 单选类型 terrain / gravity_field / geology_model 同类型替换；Three.js 下 geology_model 独占舞台、选择 three_model 取消地质模型；Three 地质模型渲染沿用 `GeologyThreeWorkbench`；`?layer=<id>` 直达（兼容 slug）自动选首选引擎、仅选目标、定位并高亮行，监听同页 query 变化；非法 id 不选并提示「未找到指定图层，可能已停用或被删除」。
- [x] **空栈画布**：Cesium / Three / Geology 仅在当前引擎栈非空时挂载；空栈显示无文案 `.canvas-blank`（深浅主题网格底、圆角、`data-preview-canvas-blank`）；旧 Cesium「当前目录暂无适用于 Cesium 的图层 / 切回 OpenLayers」与 Three 大空态在预览页不再出现；地图区域实测 1320×967（1920×1080）。

### 11.4 私有图层鉴权、直接消费 styleJson、排序与透明度

- [x] 新增 `src/utils/layerAuth.ts`：`getLayerAuthToken` / `getLayerAuthHeaderRecord` / `getLayerAuthHeaders` / `layerFetch`；仅当存在未过期登录态时追加 `Authorization: Bearer <token>`，不覆盖显式 Authorization，不向 `data:`/`blob:` 附加；外部 OSM/自定义底图不走该工具。
- [x] **OpenLayers**（`MapWorkbench.vue`）：WMS/WMTS 瓦片自定义 `setTileLoadFunction` 用 `layerFetch` 取 blob→objectURL（加载/失败 revoke，失败回退原生以触发既有瓦片错误探测）；MVT 自定义 tile loader 用 `layerFetch` 拉二进制并按瓦片 extent/projection 解析；WFS 预览、WFS 点查、瓦片错误探测均改 `layerFetch`。
- [x] **Cesium**（`CesiumWorkbench.vue`）：`authResource()` 为 terrain、3D Tiles、WMS `UrlTemplateImageryProvider`、地质 GLB `Model.fromGltfAsync` 提供带 Authorization 的 `Cesium.Resource`（子请求继承 headers，保留 `{z}/{x}/{y}` 与 `?v=`）；WFS 预览、重力 manifest/frame、地质 manifest/钻孔 JSON 全部 `layerFetch`。
- [x] **Three / 地质 / 模型**：`GeologyThreeWorkbench.vue` JSON 改 `layerFetch`、GLTFLoader 设置 `requestHeader`；`geologyTexture.ts` 贴图下载改 `layerFetch`；`threeModel.ts` GLTF/FBX/MTL/STL/PLY 设置请求头、OBJ 主文件改 `layerFetch`；`SceneWorkbench.vue` terrain/3D Tiles 改带鉴权 Resource。
- [x] **直接消费 `styleJson`**（`geologyRenderContext.ts`）：移除 `getLayer(id)` 二次拉取、`hasValidStoredToken` 门控与匿名纯色降级；流程为直接解析 `layer.styleJson` → 缺失时清单内联样式/默认样式；方案库与贴图库始终尝试（axios 自带 Bearer，失败兜底）；仅无任何规则时用内置纯色规则并提示「配色方案暂不可用」；`GeologyContextSource` 去掉 `'admin'`，`geologySchemeSourceLabel` 同步移除；Cesium 旧「未登录公开浏览或方案库不可用」文案改为「配色方案暂不可用」。
- [x] **叠加顺序**：`MapWorkbench` 以 `layers` 索引计算 zIndex（同层 bbox < WMS < MVT < WFS，后一图层任意子层高于前一图层），重排只 `setZIndex` 不重建 source；`CesiumWorkbench` 将顺序纳入 WMS 签名并 `imageryLayers.raiseToTop`（底图保持最底，不重建 provider）；WFS 实体按 `layers` 顺序加载。
- [x] **透明度实时生效**：OL WMS/MVT/WFS/bbox 全部支持 `opacity` 热更新（bbox 新增）；Cesium WMS alpha 保持实时；Cesium WFS 新增 `wfsOpacitySignature` + `applyWfsLayerOpacity` 就地调整面填充/轮廓/线/点/公告板 alpha，不重拉要素。
- [x] **Cesium 显式定位**：新增 `normalizedFocusBbox` / `pendingFocusBbox` / `applyPendingFocus`；`focusBbox` 在场景就绪前挂起，就绪后 nextTick 应用；显式定位优先于 terrain/3D Tiles/WMS/WFS/重力/地质/fallback 的自动取景；用户主动重置视角/切换重力 2D/3D 仍可覆盖。
- [x] **文案清理**：预览页及工作台相关旧「公开地图 / 公开图层 / 未登录公开浏览」文案清零；MapWorkbench 瓦片错误与要素查询错误去掉 `gis-map-server` 内部服务名；`ExploreView`、`EXPLORE_GUIDE_STEPS`、独立 PageGuideTour 全部移除。

### 11.5 验收与证据

- **构建/类型**：`corepack pnpm build`（prebuild copy cesium → `vue-tsc --noEmit` → Vite）exit 0，18.82s（最终代码）；产物新增 `LayerPreviewView-*.js` 约 40.8 kB / gzip 13.9 kB，`MapWorkbench` 412.84 kB，Cesium 异步 5,034.58 kB，仅有既有大 chunk 提示；`vue-tsc -p tsconfig.app.json --noEmit` **exit 0**（一并修复 PageGuideTour / ApiKeysView / CesiumWorkbench 三处既有类型错误）。构建日志与 QA 脚本已在验收后清理（`logs/` 本就忽略、不提交）。
- **路由/守卫/导航/指引（Playwright + 真实后端，21/21）**：未登录 `/layers/preview` → `/login?redirect=/layers/preview`、`/explore?layer=55` → `/login?redirect=/layers/preview?layer=55`；菜单「图层服务」默认展开且含两子项、无「图层浏览」；Dashboard 04 为 `<a href="/layers/preview">` 无 `_blank`；LayersView 顶部/行内预览按钮 10 个启用行全有并正确带 `?layer=`；预览 4 步页指引真实打开（`data-guide-total=4`）；无页面 JS 异常。
- **预览交互（26/26）**：目录 10 行 36px、分组计数与 `10 / 12` 一致、私有锁仅 56/58/61/63；无公开/私有筛选控件；请求仅 `/admin/layers/preview` 与 `/admin/folders/tree?scope=layer`（无 `/open/layers`、无图层详情、无 datasets）；Hover 操作/复制剪贴板/更多气泡（标识、版本、去编辑样式）；子目录仅 MVT 时 `0 / 1` 空态 + 其他引擎 `(1)` + 切至 OpenLayers 自动勾选并定位（116.3715,39.928）；搜索、目录视图、目录树筛选；收起后胶囊「图层 (10)」位于地图左上；拖拽调宽 360→440、上限夹紧 520；清空后空态与复选框复位。
- **引擎与鉴权（26/26）**：
  - Cesium 同时叠 7 层（WMS/WFS/terrain/3D Tiles/gravity/geology）并渲染 canvas；1140 个图层资源请求（`/tiles` 1126、`/ogc` 1、`/terrain` 2、`/3dtiles` 1、`/gravity` 2、`/geology` 6）全部携带 `Authorization: Bearer <token>`，0 页面错误；无旧空态/引导。
  - `?layer=63` → Three.js 仅选 63；`/geology/63/manifest.json`、4 个地层 `.glb`、`boreholes.json` 均携带 Bearer；方案库成功（4/4 地层、6 钻孔、无 `data-geology-fallback`），canvas 正常；不调用图层详情。
  - `?layer=55` → OpenLayers 仅选 55 并定位 116.3715,39.928；追加 58/56/57 后 117 个 `/tiles` `/ogc` `/mvt` 请求全部 Bearer；MVT 404 来自本机地图服务暂未出 MVT 瓦片（既有环境，不影响鉴权/错误告警）。
  - `?layer=60` → Three 单体模型，`/models/three/...glb` 带 Bearer 并渲染；非法 `?layer=99999` → 0 栈 + 提示；登录后 `/explore?layer=55` → `/layers/preview?layer=55` 正确选中并定位。
- **布局/主题/密度（8/8）**：1920×1080 深色：页面 1018 高、canvas 967 高、侧栏 360px；24 层 mock 可见 20 行（要求 16+）、行高 36px、6 组计数和 24；无自定义目录时目录下拉隐藏；浅色主题真实切图，选 2 个 WMS 后地图定位正确、无横向溢出；390×844 无横向溢出，侧栏覆盖 326px、地图同宽可收起查看。截图保留在 `logs/qa/`（`final-*.png` 为恢复基线数据后的最终态；`preview-*.png` 为临时目录/私有图层夹具下的验收态；均被 `.gitignore` 忽略）。
- **真实环境与清理**：控制面以最新已提交 `b73d291` 重新打包并在 8081 运行（仅本地构建，无后端代码改动）；验收临时创建 `__qa_preview_dir` / `__qa_child_dir` 图层目录，将 55/56/57 迁入并将 56/58/60/61/63 临时设为 private；验收后已全部迁回/删除并恢复 public，基线为 12 图层全部 public、图层目录 0 个。临时 token/captcha/QA 脚本已清理。

### 11.6 说明与遗留

- **MVT 404**：本机 `gis-map-server` 对 `/mvt/demo-vector-mvt/...pbf` 返回 404（既有环境/数据能力），前端仍按私有鉴权加载并显示既有瓦片失败告警；不阻塞预览与验收。
- **Cesium 全叠请求量**：同时叠加 7 层（含 5 个 WMS）时 Cesium 会请求大量瓦片（本次 14s 内约 1100+ 次，全部带 Bearer），属多图层叠加下的预期负载；实际单层/少量叠加正常。
- **MTL/FBX 外链贴图**：Three 0.188 的 MTLLoader/FBXLoader 内部 `TextureLoader` 使用 `<img>`，无法附加 Authorization；GLTF（FileLoader/ImageBitmapLoader）与 `.glb` 主文件、OBJ 主文件、MTL 主文件已鉴权。如后续私有模型使用 FBX/MTL 外链贴图，需要扩展为预取 blob 或自定义 LoadingManager。
- **全隐藏的非空栈**：当前显隐与入栈分离；若用户把栈内全部图层点眼睛隐藏，Cesium/Three 仍挂载（无旧左上引导条），Three 可能显示工作台自身空态；栈为空时统一显示干净占位。后续如需可再统一工作台级空态。
- **移动端**：≤720px 侧栏以覆盖层呈现，地图宽度不再被挤为 0；首屏看到的是目录面板，可点收起按钮查看地图；无需横向滚动。
- **工作台注释**：MapWorkbench/CesiumWorkbench/ThreeWorkbench 若干历史注释仍写 `Explore`；`DatasetDirectoryTree.vue` 为旧只读组件（新预览页不再使用），未在本轮清理。

## 12. 地质模型并入数据集管理（2026-12-26）

> 触发：用户要求「将地质模型合并到数据集管理里面」。本轮只调整前端信息架构与入口，不修改后端接口、数据或三维渲染链路。

- [x] **统一工作区与路由**：新增 `GeologyWorkspaceView.vue` 与 `GeologyWorkspaceTabs.vue`；地质模型工作区挂在数据集管理下，顶部页签为「数据集 / 地质建模 / 配色贴图」，对应子路由 `/datasets/geology`、`/datasets/geology/modeling`、`/datasets/geology/styles`；路由常量收口在 `src/utils/gisMeta.ts` 的 `GEOLOGY_WORKSPACE_ROUTES`，三个页面按页签按需加载（各自保持独立 chunk）。
- [x] **侧栏信息架构**：移除独立的「地质模型」一级菜单组；「数据集管理」下只保留六类资产（矢量数据 / 栅格影像 / 栅格地形 / 三维模型 / 重力数据 / 地质模型），不再把「地质建模」「配色贴图」单列为并列菜单；三个工作区子路由均归在「地质模型」下高亮，父组自动展开。
- [x] **旧链接兼容**：`/geo`、`/geo/modeling`、`/geo/styles` 原地重定向至对应新路由并保留 query/hash；`/geo/modeling?datasetId=...` 等旧书签仍可回显对应数据集。
- [x] **上下文透传**：工作区页签与页头快捷入口在切换时保留 `datasetId` / `folderId`；列表顶部「地质建模」按钮继续携带当前目录 `folderId`，详情入口与成功页继续携带 `datasetId`，返回数据集页可自动打开详情。
- [x] **联动入口与文案**：`JobsView` 高级任务的「进入地质建模」、`DatasetsView` 列表 / 详情入口、地质建模页内配色贴图与数据集快捷入口均切到新工作区路由；「钻孔建模向导」「配色方案与贴图库」统一更名为「地质建模」「配色贴图」；顶栏标题与页签命名一致（地质模型数据集 / 地质建模 / 配色贴图）。
- [x] **页面指引**：全局指引移除旧 `menu-geology` / `/geo` 展开，额外高亮只指向「数据集管理 → 地质模型」；`/datasets/geology/modeling` 使用「地质建模」重点操作指引并新增「地质模型工作区」页签步骤；`/datasets/geology/styles` 不再误命中数据集列表指引；旧路径解析保留兼容分支。
- **验收**：`pnpm build`（`vue-tsc --noEmit && vite build`）退出码 0，`GeologyWorkspaceView` 独立 chunk 6.78 kB（gzip 3.03 kB）；最终导航与命名回归 **12/12**（侧栏仅六类资产、无并列的地质工具菜单、页签为数据集 / 地质建模 / 配色贴图、三个路由标题与菜单高亮、旧深链 query/hash、页签上下文保留、390 宽无溢出、零控制台 / 页面错误）；页面指引专项 **7/7**（地质建模页 4 步且首步定位工作区页签、配色页不误命中数据集指引）。收敛前的首轮真实浏览器验收已覆盖三页签切换、详情与目录入口、JobsView 入口、向导全链路与成功页、深浅主题 × 1440/390，12 项检查 / 263 次断言全通过且未写真实库（数据集 #140 保持 ready）。证据：`logs/lead-geology-merge/followup-check.cjs`、`logs/lead-geology-merge/guide-check.cjs`、`logs/lead-geology-merge/build-followup.log`（`logs/` 被忽略，不提交）。

## 13. 图层服务导航整合（2026-12-26）

> 触发：用户要求「图层服务放到工作台下面，并且图层与样式合并到图层服务里面，就是说可以直接在发布的服务中点击修改」。

- [x] **侧栏重排**：`工作台概览 → 图层服务 → 图层预览 → 数据集管理 → 数据工坊 → 任务中心 → API Key 管理`；「图层服务」与「图层预览」提升为工作台下方的一级直达项，移除原「图层服务」父级分组与「图层与样式」子项。
- [x] **已发布服务直接修改**：`/layers` 顶栏标题改为「图层服务」，页头说明「点击行内『编辑』或服务名称即可修改样式、版本与访问范围」；行内「编辑」按钮补充 `data-layer-edit` 标识，点击进入 `/layers/:id` 编辑器（路由标题改为「编辑图层」），编辑页仍高亮「图层服务」且不误高亮「图层预览」。
- [x] **文案与指引**：图层预览空态改称「图层服务」；全局与页面指引移除 `/layers-group` 与 `menu-layers-group` 依赖，「图层服务」指引说明已发布服务行内直接编辑，预览指引改为侧栏直达；全局「图层服务与图层预览」步骤同时高亮两个新锚点。
- **验收**：`pnpm build` 通过；真实浏览器回归 **16/16**（侧栏顺序与无旧分组、`/layers` 与 `/layers/preview` 直达及高亮、行内编辑进入编辑页并正确高亮、图层服务 3 步指引与全局第 6 步、390 宽无横向溢出、零控制台 / 页面错误）。证据：`logs/lead-layer-merge/check.cjs` 与截图（`logs/` 被忽略，不提交）。

## 14. 侧栏与左侧目录栏显隐控制（2026-12-26）

> 触发：用户反馈「左边这两个页面显示和隐藏需要添加上服务，最左边的要可以隐藏起来」——图层服务、图层预览的左侧两层面板都需要可收起，最左侧主导航要能完全隐藏。

- [x] **最左侧主导航完整显隐**（`ConsoleLayout.vue`）：顶栏左侧新增「隐藏侧栏 / 显示侧栏」按钮，点击后 `NLayoutSider` 完全移除（不是仅缩成 64px 图标栏），主内容区铺满全宽；再次点击恢复。状态写入 `gis_console_sidebar_hidden_v1`，跨路由与刷新保持；窄屏 64px 折叠态仍兼容；页面指引需要侧栏时自动展开。
- [x] **图层服务目录栏可收起**（`LayersView.vue`）：页头新增「隐藏目录栏 / 显示目录栏」按钮（`data-tree-toggle`），收起后目录树隐藏、服务列表自动占满单栏；筛选、分页、编辑等状态保留，再次点击恢复。
- [x] **图层预览目录栏**：复用并验证既有「收起侧栏」与画布左上角「图层 (N)」展开按钮；隐藏全局侧栏后图层目录栏左贴视口，内层目录栏继续可独立显隐，画布可占满 1440 宽。
- [x] **页面指引**：在图层服务、图层预览与工作台账户步骤中补充两处显隐按钮说明；全局指引的侧栏展开逻辑与完全隐藏状态兼容。
- **验收**：`pnpm build` 通过；真实浏览器回归 **13/13**（默认 240px 导航 → 隐藏后 0 宽且内容 1440 全宽、跨路由与刷新保持隐藏 / 显示、图层服务目录栏隐藏后列表 1096→1392、预览目录栏左贴 0 且内层独立显隐、390 窄屏隐藏后无横向溢出、零控制台 / 页面错误）。证据：`logs/lead-panel-hide/check.cjs` 与截图（`logs/` 被忽略，不提交）。

## 15. v1.15 数据集文件下载（2026-12-26）

> 触发：下发 `docs/TASKS.md` v1.15「数据集文件下载」待办；完成后已从活跃任务移除。

- [x] **类型与 API**：`src/types/domain.ts` 新增 `DatasetDownloadType` 与 `GisDatasetDownloadUrlResponse`；`src/api/datasets.ts` 新增 `getDatasetDownloadUrl(id, type='raw')`（静默失败）与 `downloadDatasetBlob(id, type='raw')`（`responseType: 'blob'`、`timeout: 0`、静默失败）。
- [x] **单文件产物判定与下载工具**：新增 `src/utils/datasetDownload.ts`，`SINGLE_FILE_ARTIFACT_EXTENSIONS` 与后端 `SINGLE_FILE_ARTIFACT_EXTENSIONS` 12 项完全一致（tif/tiff/glb/gltf/obj/fbx/stl/ply/zip/geojson/gpkg/nc）；提供 `isSingleFileArtifactKey`、`datasetCanDownloadRaw` / `datasetHasSingleFileArtifact`、与后端规则一致的文件名推断清洗、直链/Blob 保存、直链 Range 探活及 200 JSON/HTML 错误页识别。
- [x] **列表与详情入口**：`DatasetsView.vue` 列表操作列与详情抽屉新增「下载」按钮（`data-dataset-download` / `data-detail-action="download"`）；默认下载原始文件，仅 `artifactKey` 为单文件产物的行显示下拉「下载原始文件 / 下载处理结果」。操作列宽 336→432、`scroll-x` 1120→1244，实测 6 个按钮不溢出；详情抽屉在 390 宽下拉菜单仍在视口内。
- [x] **直链优先 + 真实回退**：取 `/download-url` 后，`mode='presigned'` 先以 `GET Range: bytes=0-0` 探活（5s 超时、无 Authorization）；可访问则锚点直链下载且不请求 `/download`；`proxy`、非法/不可达直链（403/404/超时/CORS 失败）或地址接口网络/5xx/408/429 异常时，回退 `/download` 流式 Blob 并按 `filename` 保存（缺失时按数据集名+扩展名推断）。`download-url` 明确 4xx 时不再回退，直接提示后端文案。
- [x] **错误文案与拦截器**：`src/utils/http.ts` 错误拦截器改为异步解析 `responseType: 'blob'` 的 JSON 业务信封，保留后端中文 `message`；无信封的 HTTP 状态错误使用中文默认文案，不再暴露 Axios 英文 `Request failed with status code`；普通 JSON 信封与 401 处理逻辑保持不变。下载 API 均静默，由调用方只提示一次；同数据集任一下载进行中时按钮 loading 并阻止重复下载，失败/成功后 `finally` 复位。
- **验收**：`pnpm build`（`vue-tsc --noEmit && vite build`）退出码 0。真实后端 + 浏览器 QA（`logs/qa-dataset-download/run-qa.cjs`）**44/44 检查、1047/1047 断言通过**，27/27 下载产物字节与 SHA-256 核验、18 张截图；正常预签名 raw / cog artifact 下载（中文文件名 `中国_市.geojson`、`测试影像-北京RGB.tif`）、Range 探活无 Authorization、锚点 `href` 与直链一致且不请求 `/download`；proxy Blob、download-url 500→Blob、非法直链/探活 404/锚点异常→Blob 且页面不跳对象存储、download-url 4xx 不回退、Blob 400/500 中文信封与 200 JSON/HTML 错误页识别、失败提示与 loading 复位、深浅主题 × 1440/390 无横向溢出；未预期 pageerror/console/http/request 错误均为 0，写入防护 0 次非 GET 请求，验收前后 15 条真实数据集快照一致。另：单文件产物资格与后端一致（实际下拉行 63/65/135/137，138/136/140/80 等无下拉）。证据：`logs/qa-dataset-download/report/report.md`、`logs/lead-download/`（`logs/` 被忽略，不提交）。

## 16. v1.11 数据处理工具箱（2026-12-27）

> 触发：下发 `docs/TASKS.md` 第 0 节 v1.11「数据处理工具箱（类 CesiumLab 工作台）」待办；控制面同轮提供 `/api/v1/admin/toolbox/**` + `V11__toolbox_workspace_and_jobs.sql`（服务端 commit `f510e0f`）。完成后已从活跃任务移除，契约文档升至 v1.17。

- [x] **类型、接口与公共工具**：新增 `src/types/toolbox.ts`（`ToolboxTool` / `ToolboxSetting` / `ToolboxFileEntry` / `ToolboxBrowse` / `ToolboxJob` / `ToolboxJobCreateRequest` 等与数据集类别映射）；`src/api/toolbox.ts` 封装 10 个 `/api/v1/admin/toolbox/**` 接口；`src/utils/toolbox.ts` 提供状态/输入/产物中文标签、分组排序、活动任务判断、任务名/输出子目录校验、输出路径预览与扩展名格式化。
- [x] **路由、侧栏与指引**：`src/router/index.ts` 新增 `/toolbox`（标题「数据处理工具箱」）；`ConsoleLayout.vue` 在「数据工坊」之后新增 `HammerOutline` 菜单项 `menu-toolbox` 与高亮；`src/config/pageGuides.ts` 全局指引新增「数据处理工具箱」步骤（共 8 步），新增 `/toolbox` 3 步上下文指引（数据工作目录 / 三组工具卡片 / 查看进度与产物）；`JobsView.vue` 任务类型列经 `toolboxJobTypeLabel` 以中文展示 11 类工具箱任务。
- [x] **`src/views/ToolboxView.vue`**：页头展示数据目录、可读写状态、自动建目录、剩余空间、更新时间与 7 个标准子目录，含「数据目录设置 / 刷新」入口与不可用提示；三组 11 张工具卡（输入来源、可多选、支持格式、成果目录）；任务区支持工具/状态/关键词（350ms 防抖）筛选、分页、活动任务 3 秒轮询并在终态停止、产物位置复制、失败/已取消重试、待执行/运行中取消（确认框）、详情抽屉（进度、失败原因、产物完整路径复制、提交参数、处理结果、抽屉内重试/取消）；提交成功后清空筛选回第 1 页并滚动到任务区；具备加载骨架、空态、错误重试与 390 窄屏适配。
- [x] **`src/components/toolbox/ToolboxSettingsDialog.vue`**：打开读取配置（加载态、失败不渲染表单、可重试）；回显当前目录状态/可用空间/更新时间/标准子目录/允许根目录；数据目录必填，前端拦截空值、磁盘根目录与 `..`，后端错误（系统敏感目录等）内联展示并保留输入；自动创建标准子目录开关；保存成功提示并回传新配置。
- [x] **`src/components/toolbox/ToolboxFilePicker.vue`**：受控目录浏览（面包屑、上一级、刷新、新建文件夹及名称校验、截断提示、空目录、错误重试）；仅接受数据目录相对路径；扩展名不匹配文件禁用并标注「格式不支持」；单选支持文件直选与「选择当前文件夹」（根目录不可选）；多选支持跨目录勾选累加、已选摘要/移除/清空；每次打开重置到 `initialPath`；`data-selected`/`data-disabled` 等锚点稳定。
- [x] **`src/components/toolbox/ToolboxJobCreateDrawer.vue` + `src/config/toolboxParams.ts`**：11 类工具参数元数据全量覆盖（中文标签、控件、选项、范围、显隐与联动）；输入来源按工具能力切换，数据目录侧复用选择器（多选累加去重/移除/清空），平台数据集仅列 `ready` 且类别匹配项（格式转换按 `dataKind` 过滤并在切换时清理不匹配选择），加载失败可重试；输出子目录位置预览/校验与登记数据集开关；参数校验含字段名正则、数值范围与整数、级别大小关系、裁剪范围相对路径、`dataKind` 切换时 `targetFormat` 选项与复位；`sourceSrid`、`lng`/`lat`、`geometricError`、瓦片打包级别、`clipGeoJsonPath` 等可选字段留空不提交；提交成功提示、清空并关闭，失败保留表单并内联提示。
- **验收**：
  - `vue-tsc -p tsconfig.app.json --noEmit` 0 错误；`vite build` 退出码 0（`ToolboxView` chunk 78.93 kB / gzip 24.29 kB，仅既有大 chunk 提示）；另用 `HEAD + 本次提交文件` 的独立 worktree 复验类型检查与生产构建均通过（提交自包含，不依赖其他未提交改动）。
  - 真实后端 + 浏览器 QA（`logs/toolbox-qa/report/report.md`，运行编号 `20261227-191604-4fef`）：**46/46 检查、522 断言、62 张截图**。覆盖侧栏入口与直达、页头与 7 子目录、3 组 11 卡逐项对照、设置回显/前端校验/后端错误恢复/加载失败重试/同路径保存、选择器导航/新建/单选/多选/禁用/空态/真实错误重试/截断/500 重试、白模与瓦片合并多输入真实提交/登记派生数据集/取消/重试、数据集输入/详情/轮询、影像裁剪与级别校验、格式转换 `dataKind` 联动、复制/详情/筛选/分页/空态/列表 500 重试、mock 成功 100% 与失败详情、深浅主题 × 1440/390 弹窗与页面截图及无横向溢出；未预期 console/pageerror/requestfailed/HTTP≥400 为 0。
  - Lead 专项：表单与集成 **69/69**（11 工具字段覆盖/默认值/输入来源、字段名与范围校验、`dataKind`/`absolute`/`clip` 联动、多选跨目录累加、数据集类别过滤、设置前后端错误、详情/筛选/空态/清空）；任务中心中文名与页面指引 **7/7**；视觉冒烟 0 报错。证据：`logs/lead-toolbox/`、`logs/toolbox-qa/`（`logs/` 被忽略，不提交）。
  - 环境限制：运行中的 `gis-processor` 尚未注册 `toolbox_*` 任务类型，真实提交的作业被消费后可能立即失败（`UnknownJobTypeError: 未注册的 job_type ...`），故真实环境无法稳定观察运行中进度增长与成功态；轮询、100% 成功态与部分失败态用显式 mock 验证，取消/重试与真实失败详情已用真实任务验证。处理器算子落地后沿用同一接口，无需改前端。
  - 残留：本地开发库保留 19 条测试任务（18 条 `QA-` 命名 + 1 条 Lead 表单测试误提交的 `#178`；状态为 15 条已取消、4 条失败；后端无删除任务接口）；已清理全部临时 inputs/outputs 目录与 QA 派生数据集，验收结束时 `inputs` 为空、`outputs` 各分类为空。

## 17. v1.11 合并数据工坊与数据处理工具箱为单职责工具台（2026-12-27）

> 触发：下发 `docs/TASKS.md` 的 v1.11 待办「合并数据工坊与数据处理工具箱为单职责工具台」；控制面同轮完成 5 大组 20 类单职责工具（服务端 commit `3a0a1c4`），交付后契约文档为 v1.18。本轮仅改前端，未改后端业务、处理器算子或网关。并行 2 个智能体（Lead + 导航迁移线）。

- [x] **导航、路由与旧入口迁移**：`/toolbox` 作为唯一主路由（标题「数据工坊」）；`/processing` 配置原地重定向到 `/toolbox` 并保留 `query` / `hash`；`ConsoleLayout` 侧栏只保留一个「数据工坊」入口（`menu-toolbox`），移除重复「数据处理工具箱」菜单与旧高亮分支；`pageGuides` 把原「数据工坊/地质建模」与「数据处理工具箱」合并为全局 1 步（全局共 7 步），页面指引改为数据工坊 4 步，`/processing` 解析兼容到 `toolbox`。
- [x] **旧实现清理**：删除 `src/views/ProcessingView.vue`、`src/components/ProcessingWizard.vue`、`src/utils/studioTools.ts` 及已无引用的 `PROCESSING_JOB_TYPES`；`Extrude3dForm` / `Extrude3dModal` 注释同步；`DashboardView`、`JobsView`、`DatasetsView` 的「去数据工坊」入口全部指向 `/toolbox`，文案改为 5 大组 20 类单职责工具，不再出现 3 步向导 / 三组 / 11 类。任务中心「高级自定义任务」保留不变。
- [x] **20 类工具目录与类型**：`src/types/toolbox.ts` 更新分组注释与 `TOOLBOX_DATASET_CATEGORIES`（14 个支持数据集输入的工具按后端校验精确映射，格式转换按 `dataKind` 动态过滤，重投影支持矢量/影像/地形）；`src/utils/toolbox.ts` 分组顺序改为 `imagery / terrain / vector / tiles3d / postprocess`，补齐 20 类中文工具名、3 个已废弃工具的历史展示名与 7 个旧短名别名（`imagery / terrain / model / extrude / reproject / simplify / contour`），新增按数据集类别取默认工具与解析 query 工具的纯函数。
- [x] **`toolboxParams.ts` 参数与校验对齐**：移除 `toolbox_imagery_process`、`toolbox_3dtiles_process`、`toolbox_format_reproject`，按后端 `defaultParams` 与 `ToolboxServiceImpl` 补齐 20 类工具字段、中文标签、选项、范围与联动；影像切片级别 0–22、地形 0–18、矢量 0–20，矢量格式转换 `dataKind` 切换重置目标格式并按栅格隐藏 `encoding`；新增 `toolbox_model_convert`、`toolbox_3dtiles_merge`、`toolbox_3dtiles_compress` 等参数；`toolbox_imagery_mosaic` / `toolbox_terrain_mosaic` / `toolbox_3dtiles_merge` / `toolbox_tiles_package` 保持多选；影像裁剪 `clipGeoJsonPath` 改为必填文件控件（GeoJSON 选择器 + 相对路径校验，提交时去首尾空格）。
- [x] **重投影标准坐标系选择器**：`toolbox_reproject.targetSrid` 改为 `crs` 控件并复用 `CrsSelect`（按 `groupLabel` 分组、可搜索、展示名称/编号/分带或区域/推荐标记，默认 `EPSG:4490`）；保留 2000–100000 自定义 SRID 入口与范围兜底校验，`CrsSelect` 增加 `hint` 入参与 `getState().valid`，提交前拦截自定义输入为空等无效状态，切回标准坐标系可恢复；`ToolboxView` 任务详情新增「目标坐标系」，优先展示后端返回的 `targetCrsName`（缺省 `EPSG:${targetSrid}`）；数据集列表/详情继续优先展示 `crsName`、缺省 `EPSG:${srid}`。
- [x] **数据工坊页面与深链**：`ToolboxView` 页头/统计/分组图标与配色改为 5 大组 20 类；支持 `/toolbox?tool=<toolbox_xxx|旧短名>&datasetId=<id>` 自动打开对应工具抽屉并回显平台数据集；仅带 `datasetId` 时按数据集类别选择默认工具；同一组 query 只处理一次，刷新工具列表不会反复弹窗；`ToolboxJobCreateDrawer` 新增 `initialDatasetId`，深链进入时默认「平台数据集」模式；修复格式转换初始数据集在加载期间被 `dataKind` watcher 过早清空的竞态（列表加载完成后再对齐矢量/栅格与目标格式）。
- **验收**：
  - `corepack pnpm build`（`vue-tsc --noEmit && vite build`）退出码 0；`ToolboxView` 86.63 kB / gzip 26.78 kB，原 `ProcessingView` chunk 已消失，`CrsSelect` 为独立 8.65 kB chunk；仅既有大 chunk 提示。
  - 真实后端（8081，20 类工具目录）+ Vite（5173）+ 无头 Chrome 验收（`logs/lead-v111/acceptance.cjs`）：**14/14 检查、6 张截图**，覆盖唯一侧栏入口与 5 组 20 卡逐项对照、20 个工具抽屉标题与后端默认参数字段、4 个多选工具复选框、影像裁剪必填与文件选择器（含扩展名禁用）、旧 `/processing?tool=...&datasetId=...#hash` 重定向保留参数、重投影默认 4490 / 分组下拉 / 搜索 4547 / 自定义空值拦截 / 4547 回填 / 切回标准坐标系、旧短名映射、数据集页 `crsName` 与影像/矢量/地形/三维深链回显、格式转换影像自动切栅格与 GeoTIFF、Dashboard/Jobs 入口与文案、390 宽无横向溢出、任务详情 `targetCrsName` 展示（mock 列表与详情）、全程未预期 console/pageerror/requestfailed/HTTP≥400 为 0、写入防护拦截 0 次非 GET 请求。
  - 提交载荷核验（`logs/lead-payload-check.cjs`，拦截 `POST /api/v1/admin/toolbox/jobs` 不落库）：**4/4**——重投影自定义 4547（dataset 模式仅提交必要字段）、格式转换影像（`dataKind=raster`、`targetFormat=geotiff`、无 `encoding`/路径）、影像裁剪（`clipGeoJsonPath` 去空格、`cropToCutline=true`）、影像镶嵌多选（`inputPaths` 2 项而非 `inputPath`）。
  - 数据与清理：验收期间未向真实库提交任务（工具箱任务总数保持 19 条），仅创建临时 `inputs/__qa_v111_*` 夹具并在结束后删除；结束时 `inputs` 为空。证据截图与结果在 `logs/lead-v111/`（`logs/` 被忽略，不提交）。

## 18. v1.19 登录安全校验、公开授权、任务检索与资产/工具收口（2026-12-27）

> 触发：控制面在 2026-12-27 陆续完成 PoW 登录（`7946dc7`）、API Key 公开服务默认放行（`201eb00`）、开放服务目录（`c077ae1`）、任务名称/产物目录与关键字搜索（`b935099`、`8498007`）、数据工坊 17 工具与影像切片增强（`e3feee8`）。本轮完成 `docs/TASKS.md` 的 v1.9 / v1.10 服务目录说明 / v1.13 全部待办，并收尾此前未提交的 PoW、公开授权与任务搜索实现；v1.8 经核对代码已落地，仅从活跃清单移除。未改后端业务、处理器算子或网关，仅本地提交。

- [x] **登录动态安全校验（PoW）**：`src/api/auth.ts` 改为 `POST /api/v1/auth/challenge`；新增 `src/utils/pow.ts`（优先 WebCrypto，非安全上下文回退纯 JS SHA-256，支持中断）；`LoginView` 移除图形验证码，改为挑战→计算 nonce→登录，处理 40001 挑战失败、40101 口令错误与 42901 倒计时，提交按钮展示「安全校验中 / 登录中」；`http.ts` 增加错误提示去重与 401 跳转冷却，`App.vue` / `discrete.ts` 消息上限为 3。契约文档鉴权章节同步为 PoW 与双维度限流说明。
- [x] **API Key 公开服务默认放行**：`apiKeyScope.ts` 计数始终计入全部公开服务并与私有勾选/文件夹子树去重，公开图层不写入 `layerIds` 且忽略切换；`ApiKeyScopeTree.vue` 公开行展示「公开 · 默认放行」并禁用勾选；`ApiKeysView.vue` 默认「指定服务/文件夹」仅公开即可签发，摘要显示「仅公开服务（N 个）」，接入指引改为公开默认放行、私有按需授权的说明。
- [x] **开放服务目录接入说明**：API Key 接入指引新增 `GET /api/v1/open/catalog` 折叠项，说明 `X-API-Key` 必填、`mode=tree`（`folders` + `uncategorizedServices`）/ `mode=flat`（`services`）、分页与筛选参数、`total/hasMore/maxSize`，提供 tree/flat 两条可复制 curl 示例；契约文档新增 3.10 节与 `GisCatalogResponse` 类型。
- [x] **任务名称、任务搜索与类型文案**：任务列表新增「搜索任务名称、数据集或 ID」防抖关键字搜索（清空与回车联动），任务名称列/详情展示 `taskName` 与简洁中文任务类型；`GisJobView` 契约补充 `taskName`/`outputDir`；`package_3dtiles` 简写统一为「三维瓦片打包」。
- [x] **资产命名与预切片 ZIP 上传**：全站用户文案「栅格影像」→「栅格数据」、「栅格地形」→「地形数据」（含导航、数据集页、状态徽标、工作台、任务中心与页面指引），`build_cog` 短标签改为「栅格数据优化」；上传弹窗接受 `.zip`，提示原始数据与预切片瓦片包两种来源（`z/x/y` 的 png/webp/jpg 或含 `layer.json` 的 `.terrain` / Terrain-RGB），按所选文件动态显示 `ingest_imagery_tiles` / `ingest_terrain_tiles` 或 `build_cog` / `build_terrain`；两类入库任务加入任务类型筛选与类别映射。
- [x] **数据工坊收敛到 6 组 17 工具与影像切片增强**：移除 `toolbox_imagery_mosaic` / `toolbox_imagery_clip` / `toolbox_imagery_nodata` 的参数、数据集映射与当前标签，三类及更早三个复合工具共 6 条保留在历史兜底标签；`TOOLBOX_JOB_TYPE_LABELS` 与后端 17 个工具逐项对齐，分组顺序 `imagery / terrain / vector / tiles3d / postprocess / common`；影像切片支持多选栅格并通过 `inputPaths` 提交，新增数字型 `tileSrid`（3857 默认 / 4326）、`nodataColor`（不启用 / 黑色 / 白色 / 自定义 6 位 `#RRGGBB`）与 `nodataTolerance`（整数 0–50，默认 5），确认页与提交荷载同步；说明文案更新为 6 组 17 类。
- [x] **契约与待办**：契约文档升至 v1.19（登录 PoW、任务字段与搜索、开放服务目录、17 工具目录与影像切片参数、6 组 17 类）；`docs/TASKS.md` 完成项全部销项并移除，仅保留上游依赖；v1.8 三引擎兼容矩阵、Cesium OGC 叠加、独立勾选与编辑器引擎联动核对为已实现。
- **验收**：
  - `corepack pnpm build`（`vue-tsc --noEmit && vite build`）退出码 0（21.78s，仅既有大 chunk 提示）。
  - 真实后端（8081，最新 17 工具与 PoW）+ Vite（5173）+ 无头 Chrome（`logs/lead-v119/browser-acceptance.cjs`）：**15/15**——6 组 17 卡且下线工具不可见、多选 2 个输入、切片默认参数、默认不启用不渲染取色器、切换 4326/黑色/自定义、确认页与提交荷载（`inputPaths` 2 项、`tileSrid=4326`、`nodataColor=#808080`、`nodataTolerance=12` 且无 `inputPath`）、imagery/terrain 的 accept 与 ZIP 动态任务、标题更名、任务关键字命中 #195 与任务名称列、零非预期 console/page/http/request 错误。
  - API Key 公开授权浏览器验收（`logs/lead-v119/browser-apikeys-public.cjs`）：**4/4**——默认「仅公开服务（12 个）」、12 条公开行勾选禁用且带默认放行标记、未选私有可直接签发且提交 `allLayers=false` 与空数组、成功摘要与零非预期错误；`browser-auth-apikeys.cjs`：**2/2**——真实 UI PoW 登录进入 API Key 页、展开接入指引可见 open/catalog tree/flat 示例与 50 条上限（截图为 `logs/lead-v119/`，均不提交）。
  - 接口实测（`logs/lead-v119/probe.cjs`）：`/toolbox/tools` 为 6 组 17 个且 imagery_tiles 默认参数与多选标记正确；`/admin/jobs` 关键字可命中任务名称、ID 与中文片段；临时密钥访问 `/open/catalog` 的 tree/flat 均返回 12 个公开服务、`maxSize=50`、`hasMore=false`，缺省密钥返回 401/40101，访问 `/open/layers` 同样返回 12 个公开服务；临时密钥与绑定已按 `__qa_v119_catalog_` 前缀从本地库清理，未向真实库新增任务或数据集。

## 19. v1.20 影像切片原始坐标系探测与手动指定（2026-12-28）

> 触发：下发 `docs/TASKS.md` v1.20 待办与契约 3.9 `POST /api/v1/admin/toolbox/files/inspect-crs`；契约文档同步 v1.20。本轮仅改前端，未改后端业务、地图服务与处理器。

- [x] **类型与接口**：`src/types/toolbox.ts` 新增 `ToolboxFileCrsResult` / `ToolboxCrsInspectView`；`src/api/toolbox.ts` 新增 `inspectToolboxRasterCrs(paths)` 调用 `POST /api/v1/admin/toolbox/files/inspect-crs`（`{ paths }`）。
- [x] **工具参数配置**：`src/config/toolboxParams.ts` 为 `toolbox_imagery_tiles` 增加可选 `sourceSrid`（`crs` 控件复用 `CrsSelect`，2000–100000 校验，留空不提交）；`serializeToolboxParamValue` 对 `crs` 按数字提交。
- [x] **抽屉自动探测与联动**：`ToolboxJobCreateDrawer.vue` 仅对影像切片：工作目录模式在输入选择/移除/清空或切换回工作目录时自动调用探测接口，序号防竞态并静默失败兜底；平台数据集模式直接读取所选数据集的 `srid` / `crsName`；第 2 步展示状态提示（已识别 / 缺失高亮并聚焦原始坐标系字段、无地理定位补充配准提示 / 多幅不一致 / 格式不支持 / 读取失败）。
- [x] **校验与确认页**：`needsManualSrid` 为真且未填 `sourceSrid` 时阻止继续并提示；第 4 步摘要展示自动识别或手动指定的原始坐标系。
- **验证**：`vue-tsc --noEmit` 与 `vite build` 均通过；真实浏览器打开影像切片向导核验第 1 步输入选择、第 2 步 `sourceSrid` 控件与状态提示（本机控制面 `/files/inspect-crs` 当前返回 50000，前端按读取失败提示并允许手动指定）。

## 20. v1.21 QGIS 风格矢量样式配置面板重构与 V12 目录表拆分兼容（2026-12-28）
> 触发：下发 `docs/TASKS.md` v1.21 P0「QGIS 风格矢量样式配置面板重构」「开放 mvt / wfs 矢量样式编辑」与「目录表拆分兼容（V12）」待办；完成后已从活跃任务移除。本轮仅改前端，未改后端业务、地图服务与处理器。

- [x] **样式类型与接口**：`src/types/domain.ts` 同步 v1.21 `GisStyleConfig`（`renderMode`、`point`、`line`、`polygon`、`label`、`categorized`、`graduated`、`raster` 与 `GisSymbolOverride`），保留 `LayerStyle` 别名；新增 `GisDatasetFieldStatsView`；`src/api/datasets.ts` 新增 `getDatasetFieldStats(id, { field, mode, classes, limit })` 调用 `GET /api/v1/admin/datasets/{id}/field-stats`。
- [x] **样式归一与预设工具**：新增 `src/utils/gisStyle.ts`：默认/归一化（兼容旧版 6 个扁平字段回显、影像 `fillOpacity` 回退）、提交载荷生成与校验（对齐后端点符号/颜色/范围/字段名规则）、几何类型识别、5 套风格预设（浅色行政区 / 道路双线描边 / 水系蓝线 / 醒目兴趣点 / 高对比标注）、12 色分类色板、4 套分级色带（蓝渐变 / 绿黄红 / Viridis / 暖色）。
- [x] **样式配置面板**：新增 `src/components/style/LayerStylePanel.vue` 与 `LayerStylePreview.vue`：顶部风格预设一键套用 + 实时 SVG 符号/图例预览卡片；单一符号按点/线/面智能分组并按数据集几何类型默认展开；分类渲染支持选择字段、一键分类（`/field-stats` distinct）、色板自动分配、图例名/颜色/取值可编辑、增删行与「其他」兜底；分级渲染支持数值字段、2–20 级、等间距/分位数、色带切换、自动分级（`/field-stats` range）、区间手动微调、增删区间与「其他」兜底；独立「文字标注」折叠区（启用、字段、字号、颜色/透明度、光晕、放置方式、偏移、防重叠、最小/最大显示层级）；imagery 图层仅显示不透明度与重采样方式（最近邻/双线性/兰索斯）；界面文案均为自然中文，不暴露内部字段名与技术术语。
- [x] **开放 mvt / wfs 样式编辑**：`LayerEditorView.vue` 对 `mvt` / `wfs` 同样展示「样式配置」页签并随保存提交 `style`；旧样式回显、影像 WMS 与地质模型既有行为保留；样式版本标签文案改为「版本 vN」。
- [x] **内置预览优先消费 styleJson**：`MapWorkbench.vue` 对 MVT / WFS 优先按 `styleJson` 渲染（单符号 / 分类 / 分级 / 文字标注 / 道路外轮廓 / 线型端点 / 透明度），缺省回退原主题色；样式变化就地替换样式函数不重建数据源/不重复拉取要素；`CesiumWorkbench.vue` 的 WFS 叠加同步读取 `styleJson`（按要素分类/分级配色、点线面基础样式、标注文本与透明度），样式/透明度变化就地重着色。
- [x] **V12 目录表拆分兼容**：`src/api/folders.ts` 的 `updateFolder` / `deleteFolder` 支持可选 `scope?: FolderScope` 查询参数（`PATCH/DELETE /api/v1/admin/folders/{id}?scope=...`），兼容旧调用不传；`FolderTreePanel.vue` 重命名、移动、删除时直接透传当前 `props.scope`。
- **验证**：`vue-tsc --noEmit` 退出码 0；`vite build` 通过（仅既有大 chunk 提示）；浏览器 mock 烟测 27/27（预设、几何分组自动展开、一键分类/自动分级、图例增删、文字标注、MVT/WFS 提交结构化 `style` 与旧版扁平字段、新页面 WFS 提交、影像仅光栅控件、默认 mock 零 console/pageerror）；OpenLayers 样式函数单测覆盖点/线/面、外轮廓、虚线、分类/分级与标注层级；目录 `scope` 查询参数与 `field-stats` 查询参数经浏览器请求 URL 核验。
