import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type { PageQuery, PageResult } from '@/types/api'
import type {
  AssetCategory,
  CreateDatasetRequest,
  DatasetDownloadType,
  DatasetStatus,
  GisDataset,
  GisDatasetDownloadUrlResponse,
  GisDatasetFieldStatsView,
  PresignRequest,
  PresignResponse,
} from '@/types/domain'

export interface DatasetListQuery extends PageQuery {
  category?: AssetCategory
  status?: DatasetStatus
  q?: string
  /** 数据集文件夹 ID；`0` 表示未分类，缺省表示全部目录。 */
  folderId?: number
  /** 是否将子目录中的数据集一并返回；默认 `false`。 */
  includeSubfolders?: boolean
}

export function listDatasets(
  params: DatasetListQuery = {},
  config?: AxiosRequestConfig,
): Promise<PageResult<GisDataset>> {
  return http.get<PageResult<GisDataset>>('/api/v1/admin/datasets', {
    ...config,
    params: { ...config?.params, ...params },
  })
}

/** 语义化别名，与契约文档中的 `fetchDatasets` 命名保持一致。 */
export const fetchDatasets = listDatasets

export function getDataset(id: number): Promise<GisDataset> {
  return http.get<GisDataset>(`/api/v1/admin/datasets/${id}`)
}

export function uploadDataset(
  formData: FormData,
  onProgress?: (percent: number) => void,
  folderId?: number | null,
): Promise<GisDataset> {
  // multipart 上传：folderId 由调用方传入（0/缺省均表示未分类），避免各调用点重复 append。
  if (folderId !== undefined && folderId !== null && !formData.has('folderId')) {
    formData.append('folderId', String(folderId))
  }
  return http.post<GisDataset>('/api/v1/admin/datasets/upload', formData, {
    timeout: 0,
    onUploadProgress: (evt) => {
      if (onProgress && evt.total && evt.total > 0) {
        onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)))
      }
    },
  })
}

export function presignDataset(payload: PresignRequest): Promise<PresignResponse> {
  return http.post<PresignResponse>('/api/v1/admin/datasets/presign', payload, {
    silentError: true,
  })
}

export function createDataset(payload: CreateDatasetRequest): Promise<GisDataset> {
  return http.post<GisDataset>('/api/v1/admin/datasets', payload)
}

/**
 * 获取数据集文件下载地址（原始文件或单文件处理结果）。
 * 失败时静默，由调用方按「直链 → 代理 Blob」的顺序统一兜底并提示。
 */
export function getDatasetDownloadUrl(
  id: number,
  type: DatasetDownloadType = 'raw',
): Promise<GisDatasetDownloadUrlResponse> {
  return http.get<GisDatasetDownloadUrlResponse>(`/api/v1/admin/datasets/${id}/download-url`, {
    params: { type },
    silentError: true,
  })
}

/**
 * 以二进制流下载数据集文件（后端代理 / 本地存储模式，或预签名直链失败时的兜底）。
 * 返回 Blob，由调用方按 filename 触发浏览器保存。
 */
export function downloadDatasetBlob(
  id: number,
  type: DatasetDownloadType = 'raw',
): Promise<Blob> {
  return http.get<Blob>(`/api/v1/admin/datasets/${id}/download`, {
    params: { type },
    responseType: 'blob',
    timeout: 0,
    silentError: true,
  })
}

export interface UpdateDatasetRequest {
  name?: string
  /** 目标文件夹 ID；`0` 或 moveToRoot=true 表示移回根目录（未分类）。 */
  folderId?: number | null
  moveToRoot?: boolean
}

/** 更新数据集元数据（重命名 / 调整所属文件夹）。 */
export function updateDataset(id: number, payload: UpdateDatasetRequest): Promise<GisDataset> {
  return http.patch<GisDataset>(`/api/v1/admin/datasets/${id}`, payload)
}

export interface BatchMoveResult {
  moved: number
}

/** 批量移动数据集到目标文件夹；`folderId` 为 null/0 表示移回根目录（未分类）。 */
export function moveDatasets(
  ids: number[],
  folderId?: number | null,
): Promise<BatchMoveResult> {
  return http.post<BatchMoveResult>('/api/v1/admin/datasets/move', {
    ids,
    folderId: folderId ?? null,
  })
}

export function deleteDataset(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/datasets/${id}`)
}

export interface DatasetFieldStatsQuery {
  /** 字段名（必填） */
  field: string
  /** auto 默认 | distinct 唯一值 | range 数值区间 */
  mode?: 'auto' | 'distinct' | 'range'
  /** 分级数量 2–20，默认 5 */
  classes?: number
  /** 唯一值返回上限 1–100，默认 20 */
  limit?: number
}

/** 获取已就绪矢量数据集的字段统计（分类唯一值 / 分级断点 / 最值等）。 */
export function getDatasetFieldStats(
  id: number,
  params: DatasetFieldStatsQuery,
  config?: AxiosRequestConfig,
): Promise<GisDatasetFieldStatsView> {
  return http.get<GisDatasetFieldStatsView>(`/api/v1/admin/datasets/${id}/field-stats`, {
    ...config,
    params: { ...config?.params, ...params },
  })
}
