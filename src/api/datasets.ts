import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type { PageQuery, PageResult } from '@/types/api'
import type {
  AssetCategory,
  CreateDatasetRequest,
  DatasetStatus,
  GisDataset,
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
