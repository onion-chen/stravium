import type { AssetCategory } from '@/types/domain'
import {
  TOOLBOX_DATASET_CATEGORIES,
  type ToolboxInputMode,
  type ToolboxJob,
  type ToolboxJobStatus,
  type ToolboxTool,
} from '@/types/toolbox'

/** 输入来源中文标签。 */
export const TOOLBOX_INPUT_MODE_LABELS: Record<ToolboxInputMode, string> = {
  workspace: '数据目录',
  dataset: '平台数据集',
}

/** 任务状态中文标签。 */
export const TOOLBOX_JOB_STATUS_LABELS: Record<ToolboxJobStatus, string> = {
  pending: '等待中',
  running: '运行中',
  succeeded: '成功',
  failed: '失败',
  canceled: '已取消',
}

/** 任务状态筛选项（含「全部状态」）。 */
export const TOOLBOX_JOB_STATUS_OPTIONS: { label: string; value: ToolboxJobStatus | '' }[] = [
  { label: '全部状态', value: '' },
  { label: '等待中', value: 'pending' },
  { label: '运行中', value: 'running' },
  { label: '成功', value: 'succeeded' },
  { label: '失败', value: 'failed' },
  { label: '已取消', value: 'canceled' },
]

/** 工具分组展示顺序（与工具目录的六组保持一致）。 */
export const TOOLBOX_TOOL_GROUP_ORDER = [
  'common',
  'imagery',
  'terrain',
  'vector',
  'tiles3d',
  'postprocess',
] as const

/** 分组中文名兜底（后端 groupLabel 缺失时使用）。 */
export const TOOLBOX_TOOL_GROUP_LABELS: Record<string, string> = {
  imagery: '栅格与影像处理',
  terrain: '地形数据处理',
  vector: '矢量数据处理',
  tiles3d: '三维数据与模型切片',
  postprocess: '瓦片与模型后处理',
  common: '通用工具',
}

/** 产物分类目录中文名（用于输出位置提示）。 */
export const TOOLBOX_OUTPUT_CATEGORY_LABELS: Record<string, string> = {
  tiles3d: '三维切片成果',
  postprocess: '后处理成果',
  imagery: '影像成果',
  terrain: '地形成果',
  vector: '矢量成果',
}

/** 平台数据集类别中文名（工具箱选择数据集时使用）。 */
export const TOOLBOX_DATASET_CATEGORY_LABELS: Record<AssetCategory, string> = {
  vector: '矢量数据',
  imagery: '栅格数据',
  terrain: '地形数据',
  model_3d: '三维模型',
  gravity_field: '重力数据',
  geology: '地质模型',
}

/**
 * 当前 6 组 17 类数据工坊工具编码 → 中文名称。
 * 仅用于通用任务中心（JobsView）等无法直接拿到工具目录时的中文兜底展示；
 * 数据工坊页面本身始终以 `GET /api/v1/admin/toolbox/tools` 返回的名称为准。
 */
export const TOOLBOX_JOB_TYPE_LABELS: Record<string, string> = {
  toolbox_imagery_tiles: '影像切片',
  toolbox_terrain_tiles: '地形切片',
  toolbox_terrain_mosaic: '地形镶嵌',
  toolbox_dem_contour: 'DEM 等高线提取',
  toolbox_vector_tiles: '矢量切片（MVT）',
  toolbox_vector_simplify: '矢量抽稀简化',
  toolbox_reproject: '坐标系重投影',
  toolbox_format_convert: '数据格式转换',
  toolbox_white_model_3dtiles: '建筑白模切片',
  toolbox_model_to_3dtiles: '三维模型转 3D Tiles',
  toolbox_model_convert: '三维模型格式转换',
  toolbox_pointcloud_3dtiles: '点云切片',
  toolbox_osgb_3dtiles: '倾斜摄影转 3D Tiles',
  toolbox_3dtiles_transform: '3D Tiles 空间纠偏',
  toolbox_3dtiles_merge: '3D Tiles 合并',
  toolbox_3dtiles_compress: '3D Tiles 压缩优化',
  toolbox_tiles_package: '瓦片打包与格式互转',
}

/**
 * 已下线的工具仅保留中文名称，用于历史任务列表、详情、重试与取消时的展示；
 * 工具目录不再返回它们，也不能用于新提交。
 */
export const TOOLBOX_LEGACY_JOB_TYPE_LABELS: Record<string, string> = {
  toolbox_imagery_mosaic: '影像镶嵌',
  toolbox_imagery_clip: '影像裁剪',
  toolbox_imagery_nodata: '影像去黑边',
  toolbox_3dtiles_process: '3D Tiles 合并与压缩',
  toolbox_imagery_process: '影像镶嵌、裁剪与切片',
  toolbox_format_reproject: '格式转换与坐标系重投影',
}

/** 旧版数据工坊工具短名 → 新版单职责工具编码（用于兼容旧书签与旧链接）。 */
export const TOOLBOX_LEGACY_TOOL_ALIASES: Record<string, string> = {
  imagery: 'toolbox_imagery_tiles',
  terrain: 'toolbox_terrain_tiles',
  model: 'toolbox_model_to_3dtiles',
  extrude: 'toolbox_white_model_3dtiles',
  reproject: 'toolbox_reproject',
  simplify: 'toolbox_vector_simplify',
  contour: 'toolbox_dem_contour',
}

/** 数据集类别对应的默认数据工坊工具（用于「去数据工坊」入口）。 */
export const TOOLBOX_TOOL_BY_DATASET_CATEGORY: Partial<Record<AssetCategory, string>> = {
  imagery: 'toolbox_imagery_tiles',
  terrain: 'toolbox_terrain_tiles',
  model_3d: 'toolbox_model_to_3dtiles',
  vector: 'toolbox_white_model_3dtiles',
}

/** 按数据集类别取默认工具编码；重力数据、地质模型等没有对应工具时返回 null。 */
export function defaultToolboxToolForCategory(category: AssetCategory): string | null {
  return TOOLBOX_TOOL_BY_DATASET_CATEGORY[category] ?? null
}

/**
 * 解析路由 query 里的工具标识：既支持新工具编码（toolbox_xxx），
 * 也兼容旧版短名（imagery / terrain / model / extrude / reproject / simplify / contour）。
 */
export function resolveToolboxToolQuery(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const raw = value.trim()
  if (!raw) return null
  if (raw.startsWith('toolbox_')) return raw
  return TOOLBOX_LEGACY_TOOL_ALIASES[raw] ?? null
}

/** 未命中时返回 null，方便调用方回退到其他标签来源；已废弃工具仍可展示中文名。 */
export function toolboxJobTypeLabel(jobType: string | null | undefined): string | null {
  if (!jobType) return null
  return (
    TOOLBOX_JOB_TYPE_LABELS[jobType] ??
    TOOLBOX_LEGACY_JOB_TYPE_LABELS[jobType] ??
    null
  )
}

export interface ToolboxToolGroup {
  group: string
  label: string
  tools: ToolboxTool[]
}

/**
 * 按后端分组归并工具卡片：分组顺序固定为六组；未知分组按出现顺序追加在后；
 * 空分组不展示。组内保持后端返回顺序。
 */
export function groupToolboxTools(tools: ToolboxTool[]): ToolboxToolGroup[] {
  const buckets = new Map<string, ToolboxToolGroup>()
  for (const tool of tools) {
    const key = tool.group || 'other'
    let bucket = buckets.get(key)
    if (!bucket) {
      bucket = {
        group: key,
        label: tool.groupLabel || TOOLBOX_TOOL_GROUP_LABELS[key] || '其他工具',
        tools: [],
      }
      buckets.set(key, bucket)
    }
    bucket.tools.push(tool)
  }
  const ordered: ToolboxToolGroup[] = []
  for (const key of TOOLBOX_TOOL_GROUP_ORDER) {
    const bucket = buckets.get(key)
    if (bucket) {
      ordered.push(bucket)
      buckets.delete(key)
    }
  }
  for (const bucket of buckets.values()) ordered.push(bucket)
  return ordered
}

/** 任务是否仍在进行中（用于决定是否继续轮询）。 */
export function isToolboxJobActive(job: Pick<ToolboxJob, 'status'> | null | undefined): boolean {
  return job?.status === 'pending' || job?.status === 'running'
}

/** 任务列表存在进行中任务时返回 true。 */
export function hasActiveToolboxJobs(jobs: Pick<ToolboxJob, 'status'>[]): boolean {
  return jobs.some((job) => isToolboxJobActive(job))
}

/** 该工具在「平台数据集」输入模式下可选的已就绪数据集类别；空数组表示不限类别。 */
export function toolboxDatasetCategories(toolType: string): AssetCategory[] {
  return TOOLBOX_DATASET_CATEGORIES[toolType] ?? []
}

/** 任务名称校验：最多 160 个字符；返回中文错误文案或 null。 */
export function validateToolboxTaskName(value: string): string | null {
  const text = value.trim()
  if (text.length > 160) return '任务名称不能超过 160 个字'
  return null
}

const ILLEGAL_SUBDIR_CHARS = /[<>:"|?*\u0000-\u001f]/

/**
 * 自定义输出子目录名校验（位于 outputs/<分类>/ 之下）：
 * 可为空；非空时必须是相对路径，不能以斜杠或盘符开头，不能包含 `..`、非法字符，长度不超过 200。
 * 返回中文错误文案或 null。
 */
export function validateToolboxOutputSubdir(value: string): string | null {
  const raw = value.trim()
  if (!raw) return null
  if (raw.length > 200) return '输出子目录名不能超过 200 个字'
  if (raw.startsWith('/') || raw.startsWith('\\') || /^[A-Za-z]:/.test(raw)) {
    return '请填写相对名称，不要以斜杠或盘符开头'
  }
  const segments = raw.replace(/\\/g, '/').split('/')
  for (const segment of segments) {
    if (segment === '..') return '目录名不能包含 ..（上级目录符号）'
    if (ILLEGAL_SUBDIR_CHARS.test(segment)) return '目录名不能包含 < > : " | ? * 等特殊字符'
  }
  return null
}

/** 输出子目录提示：返回 outputs/<分类>/<子目录> 形式的相对位置。 */
export function toolboxOutputPreview(outputCategory: string, outputSubdir: string): string {
  const base = `outputs/${outputCategory || 'postprocess'}`
  const sub = outputSubdir.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
  return sub ? `${base}/${sub}` : `${base}/（自动生成）`
}

/** 把文件扩展名列表格式化为「.shp / .zip」形式；空列表返回空字符串。 */
export function formatToolboxExtensions(extensions: string[]): string {
  return extensions
    .filter(Boolean)
    .map((ext) => (ext.startsWith('.') ? ext : `.${ext}`))
    .join(' / ')
}
