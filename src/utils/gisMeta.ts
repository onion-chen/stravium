import type { AssetCategory, JobQueue, JobType, ServiceType } from '@/types/domain'

export const CATEGORY_LABELS: Record<AssetCategory, string> = {
  vector: '矢量',
  imagery: '栅格数据',
  terrain: '地形数据',
  model_3d: '三维模型',
  gravity_field: '重力数据',
  geology: '地质模型',
}

/** 数据集管理独立页面（v1.7 起五类）：路由、菜单、标题与展示文案。 */
export interface DatasetCategoryPageMeta {
  category: AssetCategory
  route: string
  routeName: string
  menuLabel: string
  title: string
  code: string
  description: string
  fileHint: string
  fileAccept: string
  namePlaceholder: string
  accentText: string
  accentBg: string
  accentDot: string
  accentBorder: string
  accentSoft: string
}

export const DATASET_CATEGORY_PAGES: Record<AssetCategory, DatasetCategoryPageMeta> = {
  vector: {
    category: 'vector',
    route: '/datasets/vector',
    routeName: 'dataset-vector',
    menuLabel: '矢量数据',
    title: '矢量数据集',
    code: 'VECTOR',
    description:
      'GeoJSON、Shapefile、GeoPackage 等矢量要素；入库 PostGIS 后可发布 WMS/WMTS、WFS 或 MVT 矢量瓦片服务，也可按属性高度挤出生成 3D Tiles 白模。',
    fileHint: 'GeoJSON / Shapefile(.zip) / GeoPackage / KML',
    fileAccept: '.geojson,.json,.zip,.gpkg,.shp,.kml',
    namePlaceholder: '例如：2026_全国水系矢量',
    accentText: 'text-cyan-300',
    accentBg: 'bg-cyan-500/15',
    accentDot: 'bg-cyan-300',
    accentBorder: 'border-cyan-400/35',
    accentSoft: 'bg-cyan-500/10',
  },
  imagery: {
    category: 'imagery',
    route: '/datasets/imagery',
    routeName: 'dataset-imagery',
    menuLabel: '栅格数据',
    title: '栅格数据集',
    code: 'IMAGERY',
    description:
      'GeoTIFF / 影像 DOM 等栅格数据；生成 COG 或入库预切片瓦片后发布 WMS/WMTS 栅格瓦片与影像服务。',
    fileHint: '原始影像 GeoTIFF(.tif/.tiff) / ERDAS IMG；预切片瓦片 .zip（{z}/{x}/{y}.png|webp|jpg）',
    fileAccept: '.tif,.tiff,.img,.zip',
    namePlaceholder: '例如：2026_高分影像DOM',
    accentText: 'text-amber-300',
    accentBg: 'bg-amber-500/15',
    accentDot: 'bg-amber-300',
    accentBorder: 'border-amber-400/35',
    accentSoft: 'bg-amber-500/10',
  },
  terrain: {
    category: 'terrain',
    route: '/datasets/terrain',
    routeName: 'dataset-terrain',
    menuLabel: '地形数据',
    title: '地形数据集',
    code: 'TERRAIN',
    description:
      'DEM、高程栅格等地形数据；构建 Quantized-Mesh 地形瓦片与 layer.json 地形服务。',
    fileHint: '原始 DEM(.dem) / ASCII Grid(.asc) / SRTM(.hgt) / GeoTIFF；预切片瓦片 .zip（含 layer.json 与 .terrain / Terrain-RGB 瓦片 png/webp）',
    fileAccept: '.dem,.asc,.hgt,.tif,.tiff,.zip',
    namePlaceholder: '例如：2026_区域DEM地形',
    accentText: 'text-emerald-300',
    accentBg: 'bg-emerald-500/15',
    accentDot: 'bg-emerald-300',
    accentBorder: 'border-emerald-400/35',
    accentSoft: 'bg-emerald-500/10',
  },
  model_3d: {
    category: 'model_3d',
    route: '/datasets/model_3d',
    routeName: 'dataset-model-3d',
    menuLabel: '三维模型',
    title: '三维模型数据集',
    code: 'MODEL 3D',
    description:
      '3D Tiles 包（.zip）与 GLB / GLTF / OBJ / FBX / STL / PLY / 3DS 等三维模型；上传后按文件后缀自动分流：.glb/.gltf/.obj/.fbx/.stl/.ply 走单体模型入库（提取统计与动画，可发布 Three.js 模型服务并在 Three.js 预览），其余后缀（.zip/.3ds 等）走 3D Tiles 打包（可发布 3D Tiles 服务并在 Cesium 预览）。',
    fileHint: '3D Tiles(.zip) / GLB / GLTF / OBJ / FBX / STL / PLY / 3DS',
    fileAccept: '.glb,.gltf,.obj,.fbx,.stl,.ply,.zip,.3ds',
    namePlaceholder: '例如：2026_园区建筑模型',
    accentText: 'text-indigo-300',
    accentBg: 'bg-indigo-500/15',
    accentDot: 'bg-indigo-300',
    accentBorder: 'border-indigo-400/35',
    accentSoft: 'bg-indigo-500/10',
  },
  gravity_field: {
    category: 'gravity_field',
    route: '/datasets/gravity_field',
    routeName: 'dataset-gravity-field',
    menuLabel: '重力数据',
    title: '重力数据集',
    code: 'GRAVITY FIELD',
    description:
      '静态或时变重力数据（重力场网格）；支持 NetCDF、GeoTIFF、球谐系数、规则网格 CSV/JSON 等；入库后生成标准重力数据清单与逐历元帧，可在 Cesium 中渲染色带、3D 起伏、点查与时间轴。',
    fileHint: 'NetCDF(.nc/.nc4) / GeoTIFF(.tif) / 球谐(.gfc/.shc) / CSV / JSON / ZIP',
    fileAccept: '.nc,.nc4,.tif,.tiff,.gfc,.shc,.csv,.json,.zip',
    namePlaceholder: '例如：2026_区域重力异常数据',
    accentText: 'text-rose-300',
    accentBg: 'bg-rose-500/15',
    accentDot: 'bg-rose-300',
    accentBorder: 'border-rose-400/35',
    accentSoft: 'bg-rose-500/10',
  },
  geology: {
    category: 'geology',
    route: '/datasets/geology',
    routeName: 'dataset-geology',
    menuLabel: '地质模型',
    title: '地质模型数据集',
    code: 'GEOLOGY',
    description:
      '行业规范钻孔数据（collar + strata 双表 ZIP / 双 Sheet XLSX / 单表 CSV）经质检与插值建模后生成地层 GLB、钻孔柱与 manifest，可在 Three.js 与 Cesium 中联合查看地下地质结构。',
    fileHint: '钻孔双表 ZIP / XLSX / CSV',
    fileAccept: '.zip,.xlsx,.csv',
    namePlaceholder: '例如：2026_园区勘察钻孔模型',
    accentText: 'text-orange-300',
    accentBg: 'bg-orange-500/15',
    accentDot: 'bg-orange-300',
    accentBorder: 'border-orange-400/35',
    accentSoft: 'bg-orange-500/10',
  },
}

export const DATASET_CATEGORY_PAGE_LIST: DatasetCategoryPageMeta[] = [
  DATASET_CATEGORY_PAGES.vector,
  DATASET_CATEGORY_PAGES.imagery,
  DATASET_CATEGORY_PAGES.terrain,
  DATASET_CATEGORY_PAGES.model_3d,
  DATASET_CATEGORY_PAGES.gravity_field,
  DATASET_CATEGORY_PAGES.geology,
]

/**
 * 地质模型工作区（并入数据集管理）：
 * 数据集列表、地质建模与配色贴图共用同一入口，通过顶部页签切换。
 */
export const GEOLOGY_WORKSPACE_ROUTES = {
  datasets: DATASET_CATEGORY_PAGES.geology.route,
  modeling: `${DATASET_CATEGORY_PAGES.geology.route}/modeling`,
  styles: `${DATASET_CATEGORY_PAGES.geology.route}/styles`,
} as const

export type GeologyWorkspaceTabKey = keyof typeof GEOLOGY_WORKSPACE_ROUTES

/**
 * model_3d 上传按 rawKey / 文件名后缀自动分流（与控制面默认任务分派一致）：
 * 单体模型后缀 → ingest_three_model；其余后缀（.zip / .3ds 等）→ package_3dtiles。
 */
export const MODEL_3D_STANDALONE_EXTENSIONS = [
  '.glb',
  '.gltf',
  '.obj',
  '.fbx',
  '.stl',
  '.ply',
] as const

/** 3D Tiles 打包 / 其他后缀（如 .zip、.3ds）；是否被 Worker 接受以控制面与处理器校验为准。 */
export const MODEL_3D_PACKAGE_EXTENSIONS = ['.zip', '.3ds'] as const

/** 按文件名 / rawKey 后缀推断 model_3d 上传后控制面自动投递的 jobType。 */
export function model3dAutoJobType(fileNameOrKey?: string | null): JobType {
  const lower = (fileNameOrKey ?? '').trim().toLowerCase()
  const isStandalone = MODEL_3D_STANDALONE_EXTENSIONS.some(
    (ext) => lower.endsWith(ext) && lower.length > ext.length,
  )
  return isStandalone ? 'ingest_three_model' : 'package_3dtiles'
}

/**
 * 上传后自动投递的任务类型（与后端创建/上传同事务的分派规则一致）：
 * - imagery：.zip 走 ingest_imagery_tiles，其余走 build_cog；
 * - terrain：.zip 走 ingest_terrain_tiles，其余走 build_terrain；
 * - model_3d：沿用 model3dAutoJobType（单体模型后缀 → ingest_three_model，其余 → package_3dtiles）；
 * - 其他类别沿用固定任务。
 * 未选文件时上传弹窗应说明分支规则，而不是把空文件名当作「其他」展示默认任务。
 */
export function datasetAutoJobType(
  category: AssetCategory,
  fileNameOrKey?: string | null,
): JobType | null {
  const lower = (fileNameOrKey ?? '').trim().toLowerCase()
  const isZip = lower.endsWith('.zip')
  switch (category) {
    case 'imagery':
      return isZip ? 'ingest_imagery_tiles' : 'build_cog'
    case 'terrain':
      return isZip ? 'ingest_terrain_tiles' : 'build_terrain'
    case 'model_3d':
      return model3dAutoJobType(fileNameOrKey)
    default:
      return AUTO_JOB_BY_CATEGORY[category] ?? null
  }
}

export const SERVICE_TYPE_LABELS: Record<ServiceType, string> = {
  wms_wmts: '栅格瓦片 (WMS/WMTS)',
  wfs: '矢量要素 (WFS)',
  mvt: '矢量瓦片 (MVT)',
  terrain: '地形 (Quantized-Mesh)',
  '3dtiles': '三维瓦片 (3D Tiles)',
  three_model: 'Three.js 模型 (three_model)',
  gravity_field: '重力数据 (gravity_field)',
  geology_model: '地质模型 (geology_model)',
}

/** 各服务类型支持的协议版本（V4，顺序即首选默认值） */
export const SERVICE_VERSION_OPTIONS: Record<ServiceType, string[]> = {
  wms_wmts: ['1.3.0', '1.1.1'],
  wfs: ['2.0.0', '1.1.0'],
  mvt: ['1.0'],
  terrain: ['1.0.0'],
  '3dtiles': ['1.0', '1.1'],
  three_model: ['1.0'],
  gravity_field: ['1.0'],
  geology_model: ['1.0'],
}

export const DEFAULT_SERVICE_VERSION: Record<ServiceType, string> = {
  wms_wmts: '1.3.0',
  wfs: '2.0.0',
  mvt: '1.0',
  terrain: '1.0.0',
  '3dtiles': '1.0',
  three_model: '1.0',
  gravity_field: '1.0',
  geology_model: '1.0',
}

const SERVICE_VERSION_PREFIX: Record<ServiceType, string> = {
  wms_wmts: 'WMS',
  wfs: 'WFS',
  mvt: 'MVT',
  terrain: 'Terrain',
  '3dtiles': '3D Tiles',
  three_model: 'Three.js',
  gravity_field: 'Gravity',
  geology_model: 'Geology',
}

/** 将版本规范化到该服务类型支持的列表内；缺失/非法时回退默认版本。 */
export function normalizeServiceVersion(
  serviceType: ServiceType,
  serviceVersion?: string | null,
): string {
  const allowed = SERVICE_VERSION_OPTIONS[serviceType] || []
  const normalized = typeof serviceVersion === 'string' ? serviceVersion.trim() : ''
  if (normalized && allowed.includes(normalized)) return normalized
  return DEFAULT_SERVICE_VERSION[serviceType] || allowed[0] || ''
}

/** 服务类型 + 版本展示标签：如 WMS 1.3.0 / WMS 1.1.1 / WFS 2.0.0 / Terrain 1.0.0 / 3D Tiles 1.1 */
export function formatServiceVersionLabel(
  serviceType: ServiceType,
  serviceVersion?: string | null,
): string {
  const version = normalizeServiceVersion(serviceType, serviceVersion)
  return `${SERVICE_VERSION_PREFIX[serviceType] || serviceType} ${version}`.trim()
}

export const CATEGORY_SERVICE_TYPES: Record<AssetCategory, ServiceType[]> = {
  vector: ['wms_wmts', 'wfs', 'mvt'],
  imagery: ['wms_wmts'],
  terrain: ['terrain'],
  model_3d: ['3dtiles', 'three_model'],
  gravity_field: ['gravity_field'],
  geology: ['geology_model'],
}

/**
 * 上传/创建数据集成功后，后端在同一事务中自动投递的默认处理任务。
 * imagery / terrain / model_3d 会按文件名（.zip 或单体模型后缀）分流，
 * 上传弹窗统一使用 datasetAutoJobType(category, fileNameOrKey) 推断并解释分流规则。
 */
export const AUTO_JOB_BY_CATEGORY: Partial<Record<AssetCategory, JobType>> = {
  vector: 'ingest_vector',
  imagery: 'build_cog',
  terrain: 'build_terrain',
  gravity_field: 'ingest_gravity_field',
  geology: 'probe',
}

export const CATEGORY_JOB_TYPES: Record<AssetCategory, JobType[]> = {
  vector: ['probe', 'ingest_vector', 'extrude_3dtiles', 'simplify', 'reproject', 'clip', 'buffer'],
  imagery: ['probe', 'build_cog', 'build_imagery_tiles', 'ingest_imagery_tiles', 'reproject'],
  terrain: ['probe', 'build_terrain', 'ingest_terrain_tiles', 'contour'],
  model_3d: ['probe', 'package_3dtiles', 'convert_model_3d', 'ingest_three_model'],
  gravity_field: ['probe', 'ingest_gravity_field'],
  geology: ['probe', 'build_geology_model'],
}

export const JOB_TYPE_LABELS: Record<JobType, string> = {
  probe: '元数据探测 (probe)',
  ingest_vector: '矢量入库 PostGIS (ingest_vector)',
  build_cog: '生成 COG 影像 (build_cog)',
  build_imagery_tiles: '影像瓦片切片 (build_imagery_tiles)',
  ingest_imagery_tiles: '预切片影像入库 (ingest_imagery_tiles)',
  build_terrain: '构建地形瓦片 (build_terrain)',
  ingest_terrain_tiles: '预切片地形入库 (ingest_terrain_tiles)',
  package_3dtiles: '打包 3D Tiles (package_3dtiles)',
  extrude_3dtiles: '矢量挤出白模 (extrude_3dtiles)',
  convert_model_3d: '三维模型格式转换 (convert_model_3d)',
  ingest_three_model: 'Three.js 模型入库 (ingest_three_model)',
  ingest_gravity_field: '重力数据入库 (ingest_gravity_field)',
  build_geology_model: '钻孔地质建模 (build_geology_model)',
  reproject: '坐标系重投影 (reproject)',
  simplify: '矢量抽稀简化 (simplify)',
  contour: 'DEM 等高线提取 (contour)',
  clip: '空间裁剪 (clip)',
  buffer: '缓冲区分析 (buffer)',
}

/** 面向用户的简洁中文任务类型名称（不含英文括号）。 */
export const JOB_TYPE_SHORT_LABELS: Record<string, string> = {
  probe: '元数据探测',
  ingest_vector: '矢量入库',
  build_cog: '栅格数据优化',
  build_imagery_tiles: '影像瓦片切片',
  ingest_imagery_tiles: '预切片影像入库',
  build_terrain: '地形切片',
  ingest_terrain_tiles: '预切片地形入库',
  package_3dtiles: '三维瓦片打包',
  extrude_3dtiles: '矢量挤出白模',
  convert_model_3d: '三维模型转换',
  ingest_three_model: '单体模型入库',
  ingest_gravity_field: '重力数据入库',
  build_geology_model: '三维地质建模',
  reproject: '坐标系重投影',
  simplify: '矢量抽稀简化',
  contour: '提取等高线',
  clip: '空间裁剪',
  buffer: '缓冲区分析',
}

/** 返回任务类型的简洁中文名称（不含英文括号）。 */
export function formatJobTypeShortLabel(jobType: string, fallback?: string): string {
  const short = JOB_TYPE_SHORT_LABELS[jobType]
  if (short) return short
  if (fallback && fallback.trim()) return fallback.trim()
  const raw = JOB_TYPE_LABELS[jobType as JobType]
  if (raw) {
    return raw.replace(/\s*\([^)]*\)\s*$/, '').trim()
  }
  return jobType
}

export const ALL_JOB_TYPES: JobType[] = [
  'probe',
  'ingest_vector',
  'build_cog',
  'build_imagery_tiles',
  'ingest_imagery_tiles',
  'build_terrain',
  'ingest_terrain_tiles',
  'package_3dtiles',
  'extrude_3dtiles',
  'convert_model_3d',
  'ingest_three_model',
  'ingest_gravity_field',
  'build_geology_model',
  'reproject',
  'simplify',
  'contour',
  'clip',
  'buffer',
]

/** 加工任务完成后查看/发布派生结果对应的数据集类别（build_cog/build_terrain 回写源数据集）。 */
export const JOB_DATASET_CATEGORY: Partial<Record<JobType, AssetCategory>> = {
  build_cog: 'imagery',
  build_imagery_tiles: 'imagery',
  ingest_imagery_tiles: 'imagery',
  build_terrain: 'terrain',
  ingest_terrain_tiles: 'terrain',
  convert_model_3d: 'model_3d',
  extrude_3dtiles: 'model_3d',
  ingest_three_model: 'model_3d',
  ingest_gravity_field: 'gravity_field',
  build_geology_model: 'geology',
  simplify: 'vector',
  contour: 'vector',
}

export function jobQueueOf(jobType: JobType | string): JobQueue {
  return jobType === 'probe' ? 'light' : 'heavy'
}

export function buildServiceUrl(
  layer: {
    id?: number | string
    slug: string
    serviceType: ServiceType
    styleVersion: number
    serviceVersion?: string | null
  },
  artifactKey?: string | null,
): string {
  const version = Number.isFinite(layer.styleVersion) ? layer.styleVersion : 1
  switch (layer.serviceType) {
    case 'wms_wmts':
      return `/tiles/${layer.slug}/{z}/{x}/{y}.png?v=${version}`
    case 'wfs':
      return `/ogc/wfs?service=WFS&version=${encodeURIComponent(
        normalizeServiceVersion('wfs', layer.serviceVersion),
      )}&typenames=${encodeURIComponent(layer.slug)}`
    case 'mvt':
      return `/mvt/${layer.slug}/{z}/{x}/{y}.pbf?v=${version}`
    case 'terrain':
      return `/terrain/${layer.slug}/layer.json?v=${version}`
    case '3dtiles': {
      const suffix = artifactKey ? artifactKey : `${layer.slug}/tileset.json`
      return `/3dtiles/${suffix}?v=${version}`
    }
    case 'three_model': {
      const suffix = artifactKey && artifactKey.trim() ? artifactKey.trim() : `${layer.slug}/model.glb`
      return `/models/${suffix}?v=${version}`
    }
    case 'gravity_field':
      return `/gravity/${layer.slug}/manifest.json?v=${version}`
    case 'geology_model': {
      // 分发路由 /geology/{layerId}/manifest.json 按数字图层 ID 定位，而非 slug
      const layerId = layer.id ?? layer.slug
      return `/geology/${layerId}/manifest.json?v=${version}`
    }
    default:
      return ''
  }
}
