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

/** 工具分组展示顺序（与工具目录的三组保持一致）。 */
export const TOOLBOX_TOOL_GROUP_ORDER = ['tiles3d', 'postprocess', 'processing'] as const

/** 分组中文名兜底（后端 groupLabel 缺失时使用）。 */
export const TOOLBOX_TOOL_GROUP_LABELS: Record<string, string> = {
  tiles3d: '三维数据切片',
  postprocess: '瓦片与模型后处理',
  processing: '影像、地形与矢量加工',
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
 * 11 类工具箱工具编码 → 中文名称。
 * 仅用于通用任务中心（JobsView）等无法直接拿到工具目录时的中文兜底展示；
 * 工具箱页面本身始终以 `GET /api/v1/admin/toolbox/tools` 返回的名称为准。
 */
export const TOOLBOX_JOB_TYPE_LABELS: Record<string, string> = {
  toolbox_white_model_3dtiles: '建筑白模切片',
  toolbox_model_to_3dtiles: '通用三维模型转 3D Tiles',
  toolbox_pointcloud_3dtiles: '点云切片',
  toolbox_osgb_3dtiles: '倾斜摄影（OSGB）转 3D Tiles',
  toolbox_3dtiles_transform: '3D Tiles 空间纠偏',
  toolbox_3dtiles_process: '3D Tiles 合并与压缩',
  toolbox_tiles_package: '瓦片格式互转与打包',
  toolbox_imagery_process: '影像镶嵌、裁剪与切片',
  toolbox_terrain_tiles: '地形镶嵌与切片',
  toolbox_vector_tiles: '矢量切片（MVT）',
  toolbox_format_reproject: '格式转换与坐标系重投影',
}

/** 未命中时返回 null，方便调用方回退到其他标签来源。 */
export function toolboxJobTypeLabel(jobType: string | null | undefined): string | null {
  if (!jobType) return null
  return TOOLBOX_JOB_TYPE_LABELS[jobType] ?? null
}

export interface ToolboxToolGroup {
  group: string
  label: string
  tools: ToolboxTool[]
}

/**
 * 按后端分组归并工具卡片：分组顺序固定为三组；未知分组按出现顺序追加在后；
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
    if (segment === '..') return '目录名不能包含 ..'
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
