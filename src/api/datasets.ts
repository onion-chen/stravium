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
}

export function listDatasets(params: DatasetListQuery = {}): Promise<PageResult<GisDataset>> {
  return http.get<PageResult<GisDataset>>('/api/v1/admin/datasets', { params })
}

export function getDataset(id: number): Promise<GisDataset> {
  return http.get<GisDataset>(`/api/v1/admin/datasets/${id}`)
}

export function uploadDataset(
  formData: FormData,
  onProgress?: (percent: number) => void,
): Promise<GisDataset> {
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

export function deleteDataset(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/datasets/${id}`)
}
