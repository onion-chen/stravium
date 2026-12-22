import type { Component } from 'vue'
import {
  CubeOutline,
  EarthOutline,
  GitNetworkOutline,
  GlobeOutline,
  ImageOutline,
  MapOutline,
  PrismOutline,
} from '@vicons/ionicons5'
import type { AssetCategory, JobType } from '@/types/domain'

/** 「数据工坊」（/processing）的工具分组：既有数据加工 + v1.5 新增空间分析。 */
export type StudioToolGroup = 'processing' | 'analysis'

/** 「数据工坊」的向导式工具：4 个数据加工工具 + 3 个空间分析工具。 */
export type StudioToolKey =
  | 'imagery'
  | 'terrain'
  | 'model'
  | 'extrude'
  | 'reproject'
  | 'simplify'
  | 'contour'

/** 工具的源数据上传入口（reproject 支持矢量/影像两类，其余工具仅 1 个类别）。 */
export interface StudioToolUploadLink {
  category: AssetCategory
  /** 对应数据集页名称，如「矢量数据集」 */
  label: string
  route: string
}

export interface StudioToolGroupMeta {
  key: StudioToolGroup
  title: string
  english: string
  hint: string
}

export interface StudioToolMeta {
  key: StudioToolKey
  index: string
  /** 首页分组：processing=数据加工，analysis=空间分析 */
  group: StudioToolGroup
  title: string
  english: string
  description: string
  /** 首页卡片的「输入 → 输出」标签 */
  input: string
  output: string
  icon: Component
  jobType: JobType
  /** 兼容字段：主源类别（多类别工具取第一个类别） */
  category: AssetCategory
  /** 该工具支持的全部源数据类别；向导第 1 步并行拉取这些类别的 ready 数据集 */
  categories: AssetCategory[]
  /** 兼容字段：主上传页（uploadLinks[0].route） */
  uploadRoute: string
  /** 空状态/未找到数据时引导去上传的全部数据集页 */
  uploadLinks: StudioToolUploadLink[]
  sourceLabel: string
  outputGuide: string
  accentText: string
  accentBg: string
  accentBorder: string
}

export const STUDIO_TOOL_GROUPS: StudioToolGroupMeta[] = [
  {
    key: 'processing',
    title: '数据加工',
    english: 'PROCESSING',
    hint: '切片、转格式、出白模：把 ready 数据加工成可发布产物。',
  },
  {
    key: 'analysis',
    title: '空间分析',
    english: 'SPATIAL ANALYSIS',
    hint: '重投影、抽稀、等高线：基于 ready 数据派生新的分析结果数据集。',
  },
]

export const STUDIO_TOOLS: StudioToolMeta[] = [
  {
    key: 'imagery',
    index: '01',
    group: 'processing',
    title: '影像瓦片切片',
    english: 'Imagery Tiles',
    description: '把 ready 影像切成可发布的 Web Mercator XYZ 瓦片，并自动生成派生影像数据集。',
    input: 'ready 影像',
    output: 'XYZ 瓦片',
    icon: ImageOutline,
    jobType: 'build_imagery_tiles',
    category: 'imagery',
    categories: ['imagery'],
    uploadRoute: '/datasets/imagery',
    uploadLinks: [{ category: 'imagery', label: '栅格影像数据集', route: '/datasets/imagery' }],
    sourceLabel: '影像',
    outputGuide: '栅格影像数据集',
    accentText: 'text-amber-300',
    accentBg: 'bg-amber-500/10',
    accentBorder: 'border-amber-400/35',
  },
  {
    key: 'terrain',
    index: '02',
    group: 'processing',
    title: '地形切片',
    english: 'Terrain Tiles',
    description: '将 ready 地形 DEM 构建为 Terrain-RGB 地形瓦片与 layer.json。',
    input: 'ready 地形 DEM',
    output: '地形瓦片 + layer.json',
    icon: EarthOutline,
    jobType: 'build_terrain',
    category: 'terrain',
    categories: ['terrain'],
    uploadRoute: '/datasets/terrain',
    uploadLinks: [{ category: 'terrain', label: '栅格地形数据集', route: '/datasets/terrain' }],
    sourceLabel: '地形',
    outputGuide: '栅格地形数据集',
    accentText: 'text-emerald-300',
    accentBg: 'bg-emerald-500/10',
    accentBorder: 'border-emerald-400/35',
  },
  {
    key: 'model',
    index: '03',
    group: 'processing',
    title: '三维模型格式转换',
    english: 'Model Conversion',
    description: '把 ready 三维模型转换为 glb / gltf / obj / 3dtiles，便于发布与 3D 预览。',
    input: 'ready 三维模型',
    output: '目标格式模型',
    icon: CubeOutline,
    jobType: 'convert_model_3d',
    category: 'model_3d',
    categories: ['model_3d'],
    uploadRoute: '/datasets/model_3d',
    uploadLinks: [{ category: 'model_3d', label: '三维模型数据集', route: '/datasets/model_3d' }],
    sourceLabel: '三维模型',
    outputGuide: '三维模型数据集',
    accentText: 'text-indigo-300',
    accentBg: 'bg-indigo-500/10',
    accentBorder: 'border-indigo-400/35',
  },
  {
    key: 'extrude',
    index: '04',
    group: 'processing',
    title: '矢量生成白模',
    english: 'White Model',
    description: '按属性高度把 ready 矢量面挤出为 3D Tiles 白模，自动生成派生三维模型数据集。',
    input: 'ready 矢量面',
    output: '3D Tiles 白模',
    icon: PrismOutline,
    jobType: 'extrude_3dtiles',
    category: 'vector',
    categories: ['vector'],
    uploadRoute: '/datasets/vector',
    uploadLinks: [{ category: 'vector', label: '矢量数据集', route: '/datasets/vector' }],
    sourceLabel: '矢量',
    outputGuide: '三维模型数据集',
    accentText: 'text-cyan-300',
    accentBg: 'bg-cyan-500/10',
    accentBorder: 'border-cyan-400/35',
  },
  {
    key: 'reproject',
    index: '05',
    group: 'analysis',
    title: '坐标系重投影',
    english: 'Reprojection',
    description: '把 ready 矢量或影像重投影到目标 EPSG 坐标系，自动生成同类别派生数据集。',
    input: 'ready 矢量 / 影像',
    output: '目标坐标系数据',
    icon: GlobeOutline,
    jobType: 'reproject',
    category: 'vector',
    categories: ['vector', 'imagery'],
    uploadRoute: '/datasets/vector',
    uploadLinks: [
      { category: 'vector', label: '矢量数据集', route: '/datasets/vector' },
      { category: 'imagery', label: '栅格影像数据集', route: '/datasets/imagery' },
    ],
    sourceLabel: '矢量 / 影像',
    outputGuide: '对应类别数据集',
    accentText: 'text-sky-300',
    accentBg: 'bg-sky-500/10',
    accentBorder: 'border-sky-400/35',
  },
  {
    key: 'simplify',
    index: '06',
    group: 'analysis',
    title: '矢量抽稀简化',
    english: 'Vector Simplify',
    description: '按容差抽稀 ready 矢量几何，保留拓扑并自动生成派生矢量数据集。',
    input: 'ready 矢量',
    output: '抽稀矢量',
    icon: GitNetworkOutline,
    jobType: 'simplify',
    category: 'vector',
    categories: ['vector'],
    uploadRoute: '/datasets/vector',
    uploadLinks: [{ category: 'vector', label: '矢量数据集', route: '/datasets/vector' }],
    sourceLabel: '矢量',
    outputGuide: '矢量数据集',
    accentText: 'text-violet-300',
    accentBg: 'bg-violet-500/10',
    accentBorder: 'border-violet-400/35',
  },
  {
    key: 'contour',
    index: '07',
    group: 'analysis',
    title: 'DEM 等高线提取',
    english: 'Contour Extraction',
    description: '按等高距从 ready 地形 DEM 提取等高线，自动派生矢量数据集。',
    input: 'ready 地形 DEM',
    output: '矢量等高线',
    icon: MapOutline,
    jobType: 'contour',
    category: 'terrain',
    categories: ['terrain'],
    uploadRoute: '/datasets/terrain',
    uploadLinks: [{ category: 'terrain', label: '栅格地形数据集', route: '/datasets/terrain' }],
    sourceLabel: '地形',
    outputGuide: '矢量数据集',
    accentText: 'text-rose-300',
    accentBg: 'bg-rose-500/10',
    accentBorder: 'border-rose-400/35',
  },
]

export function isStudioToolKey(value: unknown): value is StudioToolKey {
  return typeof value === 'string' && STUDIO_TOOLS.some((tool) => tool.key === value)
}

export function studioToolOf(value: unknown): StudioToolMeta | null {
  return typeof value === 'string' ? (STUDIO_TOOLS.find((tool) => tool.key === value) ?? null) : null
}

export function studioToolsOfGroup(group: StudioToolGroup): StudioToolMeta[] {
  return STUDIO_TOOLS.filter((tool) => tool.group === group)
}
