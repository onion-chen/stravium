# 已完成任务归档：2026-12-23

> 来源：`docs/TASKS.md` v1.9（`build_geology_model` 钻孔三维地质建模一期）｜状态：**已完成并验收**
> 主契约：[`../../contracts/processor.md`](../../contracts/processor.md) **v1.9**；专题设计：[`../../contracts/geology-model.md`](../../contracts/geology-model.md)
> Registry：新增 `build_geology_model`（heavy，直接重任务），默认 Registry **16 个算子**（`probe` + 15 个 heavy）。

## 1. 新增算子：`build_geology_model`（钻孔三维地质建模，heavy）

### 1.1 落地要点

- **任务/类别**：`JobType.BUILD_GEOLOGY_MODEL`；直接重任务（`job.dataset_id == dataset.id`）；`resolve_asset_kind == "geology"`；重写 `gis_core.gis_datasets` 同一数据集；`artifact_key = "geology/{datasetId}"`（精确前缀，无尾斜杠）；产物只写 `gis-models` 桶 `geology/{datasetId}/`。
- **安全**：`raw_key` 必须是 `gis-raw` 相对 Key，拒绝 URL、`/vsi*`、绝对路径、穿越、反斜杠；仅接受 `.zip/.csv/.xlsx`；ZIP 经 `safe_extract_zip` 防 Zip Slip/符号链接/Zip Bomb；XLSX 以 OOXML zip 限额解析（成员数/声明与实际字节/单元格/展开槽位）；不调用 GDAL/外部进程；不访问 `public`、`gis_outbox`、`gis_layers`、`gis-styles`。
- **输入解析**（`geology_input.py`，纯标准库）：双表 ZIP（`collar.csv`+`strata.csv`，支持顶层包裹目录/嵌套）、直接双 Sheet XLSX、直接双表/单表 CSV、单表 XLSX（任意单可用 Sheet 名，含 `collar`/`strata`），以及 ZIP 内 XLSX；UTF-8 BOM/UTF-8/GB18030/UTF-16 BOM、逗号/制表符/分号自动探测；camelCase/snake_case/大小写不敏感表头；XLSX sharedStrings/inlineStr/str/数字/布尔/公式缓存/日期序列号/1900&1904 日期系统/稀疏单元格；多候选歧义拒绝。CSV/XLSX 仅在 `collar.csv`+`strata.csv` 成对时视为双表。
- **强质检**（`geology_core.py`）：`collar.hole_id` 唯一；分层外键完整；`layer_seq` 正数且孔内唯一；深度 `0 <= top_depth < bottom_depth <= total_depth`、无重叠；缺芯（孔口/层间/孔底）Warning；跨孔同 `stratum_code` 的 `stratum_name` 与非空 `lithology_code` 一致；至少 3 个非共线建模钻孔（同时校验源坐标与 Local ENU，防止 4326 沿纬线因切平面曲率漏检共线）；无分层钻孔为 Warning，从插值采样排除但仍保留在 `boreholes.json`/`boreholeCount`（`modeledBoreholeCount` 另计）。
- **坐标归一**（`geology_crs.py`，纯标准库）：显式 `params_json.srid`；支持 EPSG:4326/4490/4610/4214/4269/4258、3857、WGS84 UTM 32601–32660/32701–32760、CGCS2000 高斯-克吕格 4491–4554（6°/3° 带号与 CM 两套）；Krüger/Karney 6 阶 TM 级数；`origin = {lng,lat,alt}` 为全部孔口质心；ENU 为 origin 高程切平面（东/北米制，Up = 高程 − origin.alt），glTF `+X=East,+Y=Up,-Z=North`；垂直孔各深度共用水平位置。地理坐标系按经纬度直通（不做 Helmert 基准转换）。
- **层序与插值**（`geology_interp.py`）：孔内 `layer_seq` 建立先后边并拓扑排序（跨孔成环则拒绝）；逐孔推导 `n+1` 个层序界面（顶面、层间界面、底面）对全部建模孔采样；`kriging`（普通克里金 + 自动指数协方差，默认）/`rbf`（薄板样条+仿射多项式+微岭）/`idw`（幂 2）；`gridSize` 默认 100（2..500）、`bufferRatio` 默认 0.1（0..1，各轴独立外扩）；样本节点复现误差 IDW 0 / kriging≤5e-9 / rbf≤1e-9。插值后逐格网 `B[k]=min(B[k],B[k-1])` 严格防穿插；缺失层在控制孔处厚度 0，缺芯间隙由下伏层吸收保持连续。四角尖灭可为严格 0；其余节点若被 clamp 为 0/亚 float32 分辨厚度，保留 ≥ max(0.1 mm, 8×float32 ULP) 的极薄正厚度，视觉/统计上等价于尖灭且避免顶底重合造成非流形/零面积三角形。
- **产物**（`geology_mesh.py` + core）：
  - `manifest.json`：`name`、`origin`、`bbox`/`bboxWgs84`、真 ENU `enuBbox`、glTF `bboxEnu`/`gltfBbox`/`localBbox`（同时给 min/max 数组与扁平字段，兼容前端两套解析器）、`elevationRange`、有序 `strata[]`（1-based `index`、`stratumCode`、`stratumName`、`lithologyCode`、`glbPath`、`averageThickness`、`thickness/topElevation/bottomElevation` 统计、`holeCount`、`vertexCount`、`triangleCount`）、`parameters`/`params`、`grid`、`surfaces` 元数据、`warnings[]`、`indexBase=1`；
  - `boreholes.json`：全部孔口（WGS84、ENU、glTF local、`wgs84`/`enu`/`local`、分层明细含正厚度、`dip=-90`、`survey=[]`、`boundaryDepths`）；
  - `model.glb`：每地层一个具名节点 `{index}_{safeCode}`（`extras` 含 stratumCode/Name/index），共享 BIN，每个节点对应完整封闭实体；
  - `strata/{index}_{stratumCode}.glb`：顶面 + 底面 + 四面侧壁；glTF Y-up；薄板样条/克里金法线；顶底面 UV=`(east,north)` 米，侧面 UV=`(累计周长 s, 绝对高程 y)` 米；接缝位置逐位一致，按位置合并后每条边恰被两个反向三角形共享，Euler=2（顶面 NE-SW / 底面 NW-SE 对角划分，2x2/3x4/4x3/5x5、整列尖灭、单角尖灭、仅一角保留厚度、RBF 大尖灭平台与内部缺层极薄层均水密）；索引按需 uint16/uint32；
  - `surfaces.bin`：小端 Float32、C 行优先、形状 `[stratumCount,2,gridSize,gridSize]`，维度 1 为 `[top,bottom]` 绝对高程，行北→南、列西→东（manifest `surfaces`/`grid` 完整描述）。
- **回写**：`status=ready`、`artifact_key="geology/{id}"`、`srid=4326`、WGS84 模型 `bbox`、`center_lng/lat/alt=origin`、`meta_json`（孔数/建模孔数/层数、`interpolation`/`parameters`、`gridSize`、`bufferRatio`、`schemeId`、`origin`、`bbox`、`elevationRange`、`grid`/`surfaces`/`model`/`strata` 摘要、`warnings`、`manifestKey`/`modelGlb`/`boreholesFile`/`surfacesFile`、`fileCount`/`totalBytes`/`files`）。
- **进度/取消**：5→15→20/25（ZIP）→35→50→70→75→75..95→96；覆盖校验、下载、解包、解析、插值各界面（核心回调）、逐文件落盘、上传前后；取消抛 `TaskCanceledError` 不回写；上传后强校验 bucket/prefix/Key 集合/文件数/总字节。
- **集成/安全加固**：`models.JobType`、`handlers/__init__.py` Registry、`resolve_asset_kind`、S3 `build_geology_prefix()`、`PostgresRepository`/`InMemoryRepository` artifact 白名单、`schema_unified.sql` 类别 CHECK、`tests/support.py`；文档 `docs/开发任务与接口契约.md` v1.9 第 5 节。前端/分发侧既有 `/geology` 路由与本产物字段对齐（`bboxEnu`/`gltfBbox`、`params`、`name`、`topElevation` 统计、`holeCount`、`schemeId` 等）。同时加固共享 `security/archive.py`：拒绝 Windows 保留设备名、路径段尾随空格/点与冒号（ADS/盘符歧义），并补 7 项回归；`raw_key` 拒绝 Windows 盘符绝对路径；EPSG:4214/4610 直通时写入基准面 Warning。

### 1.2 验证数字

- 新增测试：`tests/test_geology_model.py` 48、`test_geology_input.py` 82、`test_geology_crs.py` 268、`test_geology_interp.py` 107、`test_geology_mesh.py` 106，共 **611** 项地质专项测试；另增共享 ZIP 安全回归 7 项。
- 全量回归：`pytest -q` **1751 passed, 51 skipped**（外部 PostGIS/RabbitMQ/RustFS/GDAL 集成按既有环境条件跳过）；`ruff check .` 与 `ruff format --check .` 通过。
- 额外独立验证：缺层尖灭角点 GLB 逐 primitive 水密（合并位置后每条边恰 2 次、无零面积三角形、Euler=2；含仅一孔保留厚度、RBF 大尖灭平台与内部缺层）；三方法 100×100 性能 < 0.1s/界面；EPSG:4547/32650/4326 端到端成功；独立 PROJ 9.8.1 对照 3857/UTM/GK 精度 ≤毫米级。

### 1.3 限制与后续

- CRS 仅覆盖 EPSG:4326/4490/4610/4214/4269/4258、3857、WGS84 UTM 与 CGCS2000 高斯-克吕格 4491–4554；其它 EPSG 明确报错。地理坐标系不做基准面 Helmert 转换。
- 建模边界为钻孔 ENU 包围盒按 `bufferRatio` 外扩的规则矩形（非凸包裁切）；`gridSize` 控制在 2..500（控制面为 10..500）；`bufferRatio` 0..1。
- 缺芯间隙按下伏层上延吸收（不生成空洞）；无分层钻孔只告警并排除采样；缺少层在控制孔处精确归零，非控制处由界面插值平滑尖灭。
- `rbf` 薄板样条在稀疏/突变边界可能轻微过冲，但逐格网单调约束保证不穿插；剖面任意折线 2D/3D、断层/侵入体/透镜体、斜孔测斜仍属二期（`surfaces.bin` 与 `survey: []` 已预留）。
- `model.glb` 为按地层节点整合的总模型（相邻地层共享界面位置但各自独立封闭），不是把全部地层布尔合并成单一流形的 CAD 实体；单层 GLB 各自封闭。
