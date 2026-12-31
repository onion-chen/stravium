# 地质模型与配色贴图契约设计说明书

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 已定稿（一期） |
| 适用范围 | `stravium` Monorepo（`services/console-server`、`services/processor`、`services/map-server`、`apps/console-web`） |
| 参考规范 | GB 50021《岩土工程勘察规范》、DZ/T 0017《工程地质钻探规程》、AGS 4.x、GeoSciML、glTF 2.0 |

> **安全红线**：本文档及下游任务清单严禁写入明文数据库口令、Access Key / Secret Key 或 `JWT_SECRET`；对象存储一律只存相对 Key。

---

## 1. 资产与服务扩展

- 在现有五大空间资产基础上**新增第 6 类独立资产**：
  - `gis_datasets.category`：`geology`（中文名：**地质模型**）
  - `gis_layers.service_type`：`geology_model`
  - `gis_layers.service_version`：`1.0`（默认）
  - 兼容预览引擎（`supportedEngines`）：`["three", "cesium"]`
- **一期边界**：连续层状地层（含地层缺失与尖灭平滑处理）；断层、侵入体、透镜体与任意折线 2D/3D 剖面渲染留至二期，但一期产物通过 `surfaces.bin` 与 `survey: []` 预留无损扩展接口。

---

## 2. 行业规范钻孔数据定义

采用行业标准 **主从双表结构**（推荐 `.zip` 打包 `collar.csv` + `strata.csv`，或双 Sheet 的 `.xlsx`，Sheet 名为 `collar` 与 `strata`），同时兼容符合同一字段规范的**单表扁平 `.csv` / `.xlsx`**（每行一条分层记录，冗余携带孔口字段，便于小数据集快速导入）。控制台提供标准模板下载。

### 2.1 孔口表（`collar.csv`，每孔一行）

| 字段名 | 必填 | 类型 | 单位 / 说明 |
|---|---|---|---|
| `hole_id` | 是 | String | 钻孔唯一编号（主键，如 `ZK01`） |
| `hole_name` | 否 | String | 钻孔名称 |
| `hole_type` | 否 | Enum | `geotechnical`（工程地质）/ `hydro`（水文）/ `exploration`（勘探）/ `other` |
| `x` | 是 | Double | 东坐标 / 经度（按上传时显式选择的 `srid` 解析） |
| `y` | 是 | Double | 北坐标 / 纬度（按上传时显式选择的 `srid` 解析） |
| `elevation` | 是 | Double | 孔口标高（米，正值向上） |
| `total_depth` | 是 | Double | 终孔深度（米，`> 0`） |
| `vertical_datum` | 否 | String | 高程基准（如 `CGCS2000_1985`、`WGS84_ELLIPSOID`、`LOCAL`） |
| `survey_date` | 否 | Date | 施工 / 勘察日期（`YYYY-MM-DD`） |
| `remarks` | 否 | String | 备注 |

### 2.2 地层分层表（`strata.csv`，每孔每层一行）

| 字段名 | 必填 | 类型 | 单位 / 说明 |
|---|---|---|---|
| `hole_id` | 是 | String | 外键，关联 `collar.hole_id` |
| `layer_seq` | 是 | Integer | 自上而下层序（`1, 2, 3...`，孔内严格递增） |
| `stratum_code` | 是 | String | 地层代号 / 工程层号（如 `Q4ml`、`Q3al`、`1-1`、`2-2`），**跨孔同名层位必须一致** |
| `stratum_name` | 是 | String | 地层 / 岩性名称（如 `素填土`、`粉质粘土`、`中风化砂岩`） |
| `lithology_code` | 否 | Enum | 标准岩性分类码（用于自动匹配配色 / 贴图，见 §4.1） |
| `top_depth` | 是 | Double | 层顶埋深（米，`>= 0`，孔口向下为正） |
| `bottom_depth` | 是 | Double | 层底埋深（米，`bottom_depth > top_depth`） |
| `geologic_age` | 否 | String | 地质时代（如 `Q4`、`Q3`、`N2`、`K1`） |
| `genesis` | 否 | String | 成因类型（如 `ml` 人工堆积、`al` 冲积、`pl` 洪积、`el` 残积） |
| `description` | 否 | String | 岩性详细描述（颜色、状态、密实度、风化程度等） |

### 2.3 强制数据质检规则（入库 / 建模前自动校验）

1. **坐标系显式指定**：上传时必须指定源 `srid`（复用 `GET /api/v1/admin/crs` 目录），严禁隐式猜测。
2. **主键与外键完整**：`collar.hole_id` 全局唯一；`strata.hole_id` 必须全部存在于 `collar`。
3. **深度拓扑连续性**：同一钻孔内须满足 `0 <= top_depth < bottom_depth <= total_depth`；相邻层不得重叠（`prev.bottom_depth <= next.top_depth`）；若存在缺芯间隙（`prev.bottom_depth < next.top_depth`）则输出 Warning，不阻断建模。
4. **几何有效性**：至少 3 个非共线钻孔；单层须有足够有效点位方可参与插值。
5. **二期斜孔预留**：`boreholes.json` 中每孔固定输出 `survey: []`（一期默认垂直孔 `dip = -90°`），后续接入测斜轨迹无需变更协议。

---

## 3. Three.js + Cesium 双引擎兼容建模与产物规范

### 3.1 统一局部 ENU 坐标系与地理锚点

- `gis-processor` 将所有钻孔坐标统一转换为 `WGS84 (EPSG:4326)`，取钻孔质心作为地理锚点：
  `origin = { "lng": <deg>, "lat": <deg>, "alt": <m> }`
- 所有三维几何体在以 `origin` 为原点的**局部东北天直角坐标系（Local ENU，单位：米，遵循 glTF 2.0 Y-up：`+X = East`, `+Y = Up`, `-Z = North`）**下构建，消除大坐标 32 位浮点抖动：
  - **Three.js 视口**：直接以 `(0, 0, 0)` 为中心加载，适配轨道控制、分层剥离、垂直夸张（Z-Scale）与后续剖切。
  - **Cesium 球面场景**：使用 `Cesium.Transforms.eastNorthUpToFixedFrame(Cesium.Cartesian3.fromDegrees(lng, lat, alt))` 精确锚定，配合地表半透明（`globe.translucency`）与允许进入地下，实现影像地形与地下地质体联合展示。

### 3.2 建模算法约束（一期）

- 异步算子名称：`build_geology_model`（投递至 `heavy` 队列）。
- 插值算法参数（`params_json.interpolation`）：支持 `kriging`（默认）、`rbf`、`idw`。
- 网格分辨率（`params_json.gridSize`）：默认 `100`（如 `100×100`），建模边界支持钻孔凸包 / 外扩缓冲（`bufferRatio`）。
- 拓扑处理：按全局地层层序自上而下构建顶底面，严格执行防穿插约束（`bottom <= top`），某钻孔缺失某地层时厚度平滑归零（尖灭处理）。
- **统一世界米制 UV**：顶底面按 ENU `(x, z)` 平面投影、侧面按周长与高程 `(s, y)` 展开，确保同一贴图在水平面与立面比例一致、不拉伸。

### 3.3 产物清单（落 RustFS `gis-models` 桶：`geology/{datasetId}/`）

| 相对路径 | 格式 / MIME | 用途与说明 |
|---|---|---|
| `manifest.json` | `application/json` | 地理锚点 `origin`、包围盒（WGS84 与 Local ENU）、高程范围、有序地层列表 `strata[]`（含 `index`、`stratumCode`、`stratumName`、`lithologyCode`、平均厚度、顶底高程统计、子 GLB 相对路径 `glbPath`）、建模参数摘要 |
| `boreholes.json` | `application/json` | 质检通过后的标准化钻孔数据（含 WGS84 与 Local ENU 坐标、各孔分层明细及预留 `survey: []`），供双端渲染 3D 钻孔柱状体与点击属性拾取 |
| `model.glb` | `model/gltf-binary` | 整合总模型，按地层命名为独立封闭节点，便于 Three.js 快速整体加载 |
| `strata/{index}_{stratumCode}.glb` | `model/gltf-binary` | 按地层拆分的独立封闭 Mesh（带米制 UV），确保 Cesium 与 Three.js 均原生支持单层显隐、透明度、分层剥离、纯色 / 纹理动态切换 |
| `surfaces.bin` | `application/octet-stream` | 各层顶 / 底面规则二维高程矩阵（Float32 二进制，配合 `manifest.json` 中的网格元数据），为二期任意折线 2D/3D 地质剖面预留无损数据源 |

---

## 4. 配色方案与地层贴图系统（纯色 + 纹理双模式）

### 4.1 数据库表设计（`gis_core` Schema）

#### ① 地质贴图素材库：`gis_core.gis_geology_textures`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | BIGSERIAL PK | 主键 |
| `tenant_id` | BIGINT | 租户 ID（内置资产可为 `0` 或系统公共租户） |
| `code` | VARCHAR(64) | 唯一编码（租户内唯一） |
| `name` | VARCHAR(128) | 贴图名称 |
| `lithology_code` | VARCHAR(64) | 关联标准岩性分类码（如 `fill`、`clay`、`silty_clay`、`silt`、`sand`、`gravel`、`mudstone`、`shale`、`sandstone`、`conglomerate`、`limestone`、`granite`、`basalt`、`gneiss`、`coal` 等） |
| `is_builtin` | BOOLEAN | 是否系统内置 |
| `texture_type` | VARCHAR(32) | `color_texture`（成品彩色无缝贴图）/ `pattern_mask`（灰度或透明花纹蒙版） |
| `object_key` | VARCHAR(512) | RustFS `gis-styles` 桶相对 Key：`geology-textures/{tenantId}/{id}.{ext}` |
| `svg_pattern` | TEXT | 可选，2D 剖面矢量花纹 SVG 片段 |
| `default_uv_scale` | DOUBLE PRECISION | 默认平铺缩放倍率（默认 `1.0`） |
| `created_at` | TIMESTAMPTZ | 创建时间 |

#### ② 地质配色与贴图方案：`gis_core.gis_geology_schemes`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | BIGSERIAL PK | 主键 |
| `tenant_id` | BIGINT | 租户 ID |
| `name` | VARCHAR(128) | 方案名称 |
| `description` | TEXT | 方案说明 |
| `is_builtin` | BOOLEAN | 是否系统内置 |
| `is_default` | BOOLEAN | 是否租户默认方案 |
| `rules_json` | JSONB | 地层匹配与样式规则数组（结构见 §4.2） |
| `created_at` | TIMESTAMPTZ | 创建时间 |
| `updated_at` | TIMESTAMPTZ | 更新时间 |

### 4.2 单条规则 JSON 结构与三层兜底

```json
{
  "stratumCode": "Q4ml",
  "lithologyCode": "fill",
  "matchKeywords": ["填土", "素填土", "杂填土"],
  "fillMode": "solid",
  "color": "#C8A97E",
  "textureId": null,
  "uvScale": 1.0,
  "opacity": 1.0,
  "roughness": 0.85
}
```

- **`fillMode` 三模式兼容**（同一方案内各层可混用）：
  - `solid`：纯色填充（直接读取 `color`，零贴图依赖）；
  - `texture`：成品彩色无缝贴图；
  - `tinted_texture`：`color` 底色叠加灰度 / 透明花纹蒙版（`pattern_mask`）。
- **`color` 必填**：同时作为纯色模式填充色、图例色、`tinted_texture` 底色与贴图缺失 / 失败时的兜底色。
- **三层兜底机制（杜绝白模与报错）**：
  1. 规则未配置 `textureId` → 自动按 `color` 纯色渲染；
  2. 贴图文件缺失或网络加载失败 → 自动降级为 `color` 纯色渲染；
  3. 钻孔出现方案未命中的新地层 → 按内置高区分度地质纯色调色板自动分配纯色。
- **匹配优先级**：`stratumCode` 精确匹配 → `lithologyCode` 精确匹配 → `matchKeywords` 包含匹配 → 兜底调色板。
- **内置初始数据（Flyway `V8` 初始化）**：
  - 预置 **16~20 种** 国标常见岩性定义与默认贴图记录；
  - 预置两套内置方案：**「标准地质纯色方案」** 与 **「标准地质纹理方案」**。

### 4.3 图层 `style_json` 覆盖与缓存失效

- `geology_model` 图层的 `style_json` 结构：
  ```json
  {
    "schemeId": 1,
    "displayMode": "scheme",
    "verticalExaggeration": 1.0,
    "layerOverrides": {
      "Q4ml": {
        "fillMode": "solid",
        "color": "#C8A97E",
        "textureId": null,
        "uvScale": 1.0,
        "opacity": 1.0,
        "visible": true
      }
    }
  }
  ```
- `displayMode` 支持 `scheme`（跟随方案，默认）与 `solid`（强制纯色，用于低配端或对比分析一键切换）。
- 任意图层样式保存均原子递增 `gis_layers.style_version`，复用既有 `?v={styleVersion}` 全局缓存失效机制。

---

## 5. REST API 与只读分发路由契约

### 5.1 控制面接口（`gis-console-server`，Bearer JWT 鉴权）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/admin/geology/templates/{format}` | 下载规范钻孔模板（`format` 支持 `zip` / `xlsx` / `csv`） |
| POST | `/api/v1/admin/geology/validate` | 钻孔文件解析与质检预览（传入上传文件或 `datasetId` + 显式 `srid`，返回错误/告警列表、孔数、地层摘要与预检统计） |
| GET | `/api/v1/admin/geology/textures` | 分页 / 列表查询贴图库（含内置与租户自定义，支持 `lithologyCode`、`textureType` 过滤） |
| POST | `/api/v1/admin/geology/textures` | 上传自定义贴图至 `gis-styles` 桶并创建记录（校验 MIME 与相对 Key，禁 `..` / `/vsi`） |
| PUT / DELETE | `/api/v1/admin/geology/textures/{id}` | 修改或删除租户自定义贴图（内置贴图禁止删除 / 覆盖） |
| GET | `/api/v1/admin/geology/schemes` | 查询配色与贴图方案列表（含两套内置方案） |
| GET | `/api/v1/admin/geology/schemes/{id}` | 查询单个方案详情 |
| POST | `/api/v1/admin/geology/schemes` | 新建自定义配色方案 |
| PUT / DELETE | `/api/v1/admin/geology/schemes/{id}` | 更新或删除自定义配色方案（内置方案禁止删除，可复制派生） |
| POST | `/api/v1/admin/jobs` | 提交 `jobType = "build_geology_model"` 异步建模任务（携带 `datasetId` 与 `params`: `srid`、`interpolation`、`gridSize`、`bufferRatio`、`schemeId` 等） |

### 5.2 分发面路由（`gis-map-server`，无状态只读）

| 方法 / 路径 | 对象存储来源 | MIME / 关键响应头 | 说明 |
|---|---|---|---|
| `GET/HEAD /geology/{layerId}/{path:path}` | `gis-models` 桶：`geology/{datasetId}/{path}` | `.glb` → `model/gltf-binary`；`.json` → `application/json`；`.bin` → `application/octet-stream` | 严防路径穿越（禁 `..`）；支持 `?v={styleVersion}`、`ETag`、`Cache-Control`、CORS 与私有图层 `auth_request` 鉴权 |
| `GET/HEAD /styles/geology-textures/{path:path}` | `gis-styles` 桶：`geology-textures/{path}` | `.png/.webp/.jpg` → `image/*`；`.svg` → `image/svg+xml` | 严防路径穿越；支持 `ETag`、`Cache-Control` 与 CORS（供 Three.js / Cesium 跨域纹理采样） |
