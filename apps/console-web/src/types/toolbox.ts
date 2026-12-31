/**
 * 数据工坊（v1.13）契约类型。
 * 对应控制面 `/api/v1/admin/toolbox/**` 接口。
 */
import type { PageQuery } from './api'
import type { AssetCategory } from './domain'

/** 工具支持的输入来源：workspace=数据工作目录中的文件/文件夹；dataset=平台已有数据集。 */
export type ToolboxInputMode = 'workspace' | 'dataset'

/** 工具箱任务状态（与通用任务状态枚举一致）。 */
export type ToolboxJobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'

/** 工具目录项（GET /api/v1/admin/toolbox/tools）。 */
export interface ToolboxTool {
  toolType: string
  name: string
  /** 分组编码：imagery / terrain / vector / tiles3d / postprocess / common */
  group: string
  /** 分组中文名：栅格与影像处理 / 地形数据处理 / 矢量数据处理 / 三维数据与模型切片 / 瓦片与模型后处理 / 通用工具 */
  groupLabel: string
  /** 产物分类目录：tiles3d / postprocess / imagery / terrain / vector */
  outputCategory: string
  description: string
  supportedInputModes: ToolboxInputMode[]
  /** 允许的文件扩展名（小写、不带点）；文件夹输入始终允许。 */
  acceptedExtensions: string[]
  /** 是否支持一次选择多个输入项（如多幅栅格合并切片）。 */
  supportsMultiInput: boolean
  /** 工具默认参数（键值对）。 */
  defaultParams: Record<string, unknown>
}

/** 数据工作目录配置（GET/PUT /api/v1/admin/toolbox/settings）。 */
export interface ToolboxSetting {
  dataDir: string
  exists: boolean
  writable: boolean
  autoCreateSubdirs: boolean
  /** 管理员允许的数据根目录范围；为空表示未额外限制。 */
  allowedRoots: string[]
  /** 标准子目录逻辑名 → 相对路径（如 inputs、outputs/tiles3d、.tmp）。 */
  standardDirs: Record<string, string>
  usableSpaceBytes: number | null
  updatedAt: string | null
}

/** 更新数据工作目录配置请求（PUT /api/v1/admin/toolbox/settings）。 */
export interface ToolboxSettingUpdateRequest {
  dataDir: string
  autoCreateSubdirs?: boolean
}

/** 工作目录中的文件或文件夹条目。 */
export interface ToolboxFileEntry {
  name: string
  /** 相对数据工作目录的路径（使用 `/` 分隔）。 */
  relativePath: string
  directory: boolean
  sizeBytes: number
  lastModified: string | null
  /** 小写扩展名（不含点）；文件夹为空字符串。 */
  extension: string
}

/** 目录浏览结果（GET /api/v1/admin/toolbox/files）。 */
export interface ToolboxBrowse {
  dataDir: string
  /** 当前相对路径；空字符串表示根目录。 */
  currentPath: string
  /** 上级相对路径；根目录时为 null。 */
  parentPath: string | null
  /** 条目过多时仅返回前若干项。 */
  truncated: boolean
  entries: ToolboxFileEntry[]
}

/** 单个文件的原始坐标系探测结果（POST /api/v1/admin/toolbox/files/inspect-crs）。 */
export interface ToolboxFileCrsResult {
  relativePath: string
  hasCrs: boolean
  srid: number | null
  crsName: string | null
  hasGeoTransform: boolean
  source: 'geotiff' | 'prj' | 'aux_xml' | 'vrt' | 'unsupported' | 'none'
}

/** 影像切片原始坐标系探测结果（POST /api/v1/admin/toolbox/files/inspect-crs）。 */
export interface ToolboxCrsInspectView {
  status: 'detected' | 'missing' | 'mixed' | 'unsupported'
  detectedSrid: number | null
  detectedCrsName: string | null
  needsManualSrid: boolean
  message: string
  files: ToolboxFileCrsResult[]
}

/** 工具箱任务视图。 */
export interface ToolboxJob {
  id: number
  taskName: string
  toolType: string
  toolName: string
  /** 关联的数据集 ID（平台数据集输入或注册后的产物数据集）。 */
  datasetId: number | null
  status: ToolboxJobStatus
  progress: number | null
  /** 产物相对目录（如 outputs/tiles3d/2026...）。 */
  outputDir: string | null
  /** 产物绝对路径。 */
  outputFullPath: string | null
  paramsJson: string | null
  resultJson: string | null
  errorMessage: string | null
  traceId: string | null
  startedAt: string | null
  finishedAt: string | null
  createdAt: string
  updatedAt: string
}

/** 任务列表查询参数（GET /api/v1/admin/toolbox/jobs）。 */
export interface ToolboxJobListQuery extends PageQuery {
  toolType?: string
  status?: ToolboxJobStatus | ''
  keyword?: string
}

/** 提交工具箱任务请求（POST /api/v1/admin/toolbox/jobs）。 */
export interface ToolboxJobCreateRequest {
  toolType: string
  taskName?: string
  inputMode: ToolboxInputMode
  /** 单输入相对路径（inputMode=workspace 且单选时使用）。 */
  inputPath?: string
  /** 多输入相对路径列表（支持多选的工具使用）。 */
  inputPaths?: string[]
  /** 平台已有数据集 ID（inputMode=dataset 时必填）。 */
  datasetId?: number
  /** 自定义输出子目录名（位于 outputs/<分类>/ 下）。 */
  outputSubdir?: string
  registerAsDataset?: boolean
  params?: Record<string, unknown>
}

/**
 * 输入类型对应的平台数据集类别（与后端校验保持一致）。
 * 未列出的工具只支持从数据目录选择输入，或没有额外的数据集类别限制。
 */
export const TOOLBOX_DATASET_CATEGORIES: Record<string, AssetCategory[]> = {
  toolbox_imagery_tiles: ['imagery'],
  toolbox_terrain_tiles: ['terrain'],
  toolbox_dem_contour: ['terrain'],
  toolbox_vector_tiles: ['vector'],
  toolbox_vector_simplify: ['vector'],
  toolbox_reproject: ['vector', 'imagery', 'terrain'],
  toolbox_format_convert: ['vector', 'imagery'],
  toolbox_white_model_3dtiles: ['vector'],
  toolbox_model_to_3dtiles: ['model_3d'],
  toolbox_model_convert: ['model_3d'],
  toolbox_3dtiles_transform: ['model_3d'],
  toolbox_3dtiles_compress: ['model_3d'],
}
