import { http } from '@/utils/http'

/**
 * 工作台概览聚合接口（GET /api/v1/admin/overview）。
 *
 * 后端契约：envelope `{ code, message, data, traceId }`，`http` 已解包 `data`：
 * ```
 * {
 *   datasets: { total, ready, processing, failed,
 *               byCategory: { vector, imagery, terrain, model_3d, gravity_field, geology } },
 *   jobs: { active, failed },
 *   layers: { total, publicCount },
 *   recentJobs: GisJobView[]
 * }
 * ```
 * 本文件同时提供逐分区容错规范化：请求成功但个别分区缺失/格式异常时，只把受影响分区
 * 降级为 null / “—”，其余分区照常展示，且不会因脏数据抛出运行时异常。
 */

/** 六类资产（与后端 overview.byCategory 的 key 一一对应；three_model 已并入 model_3d）。 */
export const OVERVIEW_CATEGORIES = [
  'vector',
  'imagery',
  'terrain',
  'model_3d',
  'gravity_field',
  'geology',
] as const
export type OverviewCategory = (typeof OVERVIEW_CATEGORIES)[number]
export type OverviewCategoryCounts = Record<OverviewCategory, number>

/** 概览接口原始分区类型（后端契约）。 */
export interface OverviewDatasets {
  total: number
  ready: number
  processing: number
  failed: number
  byCategory: OverviewCategoryCounts
}

export interface OverviewJobs {
  active: number
  failed: number
}

export interface OverviewLayers {
  total: number
  publicCount: number
}

/** 概览内嵌的最近任务（后端 GisJobView 的展示子集，工作台表格仅依赖这些字段）。 */
export interface OverviewRecentJob {
  id: number
  datasetId: number | null
  taskName: string | null
  outputDir: string | null
  jobType: string
  queue: string
  status: string
  progress: number
  createdAt: string
}

/** GET /api/v1/admin/overview 的 data 契约。 */
export interface AdminOverview {
  datasets: OverviewDatasets
  jobs: OverviewJobs
  layers: OverviewLayers
  recentJobs: OverviewRecentJob[]
}

/** 容错后的数据集分区：缺失/非法的字段为 null。 */
export interface SafeOverviewDatasets {
  total: number | null
  ready: number | null
  processing: number | null
  failed: number | null
  /**
   * byCategory 整个缺失/非法时为 null；单个分类缺失时该分类为 null。
   * 例外：旧后端未返回 geology 时按 0 处理（兼容升级前的概览响应，不触发降级提示）。
   */
  byCategory: Record<OverviewCategory, number | null> | null
}

export interface SafeOverviewJobs {
  active: number | null
  failed: number | null
}

export interface SafeOverviewLayers {
  total: number | null
  publicCount: number | null
}

/**
 * 工作台消费的概览快照：
 * - 分区整体缺失/格式异常 → 该分区为 null（UI 显示 “—” 并提示重试）；
 * - recentJobs 为 null 表示数组缺失/非法（或全部条目均损坏）；空数组表示确实没有任务。
 */
export interface OverviewSnapshot {
  datasets: SafeOverviewDatasets | null
  jobs: SafeOverviewJobs | null
  layers: SafeOverviewLayers | null
  recentJobs: OverviewRecentJob[] | null
}

/** 尚未取得任何数据（或请求失败）时的全降级快照。 */
export function emptyOverviewSnapshot(): OverviewSnapshot {
  return { datasets: null, jobs: null, layers: null, recentJobs: null }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 把未知值规范为非负整数计数；数字字符串兼容，其余（缺失、NaN、对象等）返回 null。 */
function toCount(value: unknown): number | null {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? Math.max(0, Math.trunc(value)) : null
  }
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? Math.max(0, Math.trunc(parsed)) : null
  }
  return null
}

function toText(value: unknown): string | null {
  if (typeof value === 'string') return value.trim() === '' ? null : value
  return null
}

function normalizeDatasets(raw: unknown): SafeOverviewDatasets | null {
  if (!isRecord(raw)) return null

  let byCategory: Record<OverviewCategory, number | null> | null = null
  if (isRecord(raw.byCategory)) {
    const source = raw.byCategory
    byCategory = {
      vector: toCount(source.vector),
      imagery: toCount(source.imagery),
      terrain: toCount(source.terrain),
      model_3d: toCount(source.model_3d),
      gravity_field: toCount(source.gravity_field),
      // v1.10 新增分类：旧后端响应中没有该 key 时按 0 处理，避免工作台误报「分类统计降级」；
      // key 存在但值非法（null / NaN / 对象等）仍返回 null，如实提示该分类不可用。
      geology: Object.prototype.hasOwnProperty.call(source, 'geology')
        ? toCount(source.geology)
        : 0,
    }
  }

  return {
    total: toCount(raw.total),
    ready: toCount(raw.ready),
    processing: toCount(raw.processing),
    failed: toCount(raw.failed),
    byCategory,
  }
}

function normalizeJobs(raw: unknown): SafeOverviewJobs | null {
  if (!isRecord(raw)) return null
  return {
    active: toCount(raw.active),
    failed: toCount(raw.failed),
  }
}

function normalizeLayers(raw: unknown): SafeOverviewLayers | null {
  if (!isRecord(raw)) return null
  return {
    total: toCount(raw.total),
    publicCount: toCount(raw.publicCount),
  }
}

function normalizeRecentJobs(raw: unknown): OverviewRecentJob[] | null {
  if (!Array.isArray(raw)) return null
  const jobs: OverviewRecentJob[] = []

  for (const item of raw) {
    if (!isRecord(item)) continue
    const id = toCount(item.id)
    const status = toText(item.status)
    // 缺少可识别 id 或状态的条目无法在表格中安全展示，跳过。
    if (id === null || status === null) continue
    const progress = toCount(item.progress)
    jobs.push({
      id,
      datasetId: toCount(item.datasetId),
      taskName: toText(item.taskName),
      outputDir: toText(item.outputDir),
      jobType: toText(item.jobType) ?? 'unknown',
      queue: toText(item.queue) ?? 'unknown',
      status,
      progress: progress === null ? 0 : Math.min(100, progress),
      createdAt: toText(item.createdAt) ?? '',
    })
  }

  // 非空数组但所有条目均损坏：整体降级，避免误显示为「暂无任务」。
  if (raw.length > 0 && jobs.length === 0) return null
  return jobs
}

/**
 * 将概览接口的未知返回值规范化为可安全渲染的快照。
 * 永不抛出：非对象整体返回全降级快照；各分区独立容错。
 */
export function normalizeOverview(raw: unknown): OverviewSnapshot {
  const source = isRecord(raw) ? raw : {}
  return {
    datasets: normalizeDatasets(source.datasets),
    jobs: normalizeJobs(source.jobs),
    layers: normalizeLayers(source.layers),
    recentJobs: normalizeRecentJobs(source.recentJobs),
  }
}

/**
 * 拉取工作台概览（单请求替代首页原先 13 个并发列表请求）。
 * 请求失败（网络/HTTP/业务错误）时保持 reject，由调用方展示错误/重试并把指标置为 “—”；
 * 请求成功但响应结构不完整时返回逐分区降级后的快照，不抛出异常。
 */
export async function fetchOverview(): Promise<OverviewSnapshot> {
  const data = await http.get<unknown>('/api/v1/admin/overview')
  return normalizeOverview(data)
}
