import { http } from '@/utils/http'
import type { AxiosRequestConfig } from 'axios'
import type { PageQuery, PageResult } from '@/types/api'
import type {
  GisLayer,
  LayerVisibility,
  SaveLayerRequest,
  ServiceType,
} from '@/types/domain'

export interface LayerListQuery extends PageQuery {
  serviceType?: ServiceType
  visibility?: LayerVisibility
  enabled?: boolean
  /** 图层文件夹 ID；`0` 表示未分类，缺省表示全部目录。 */
  folderId?: number
  /** 是否将子目录中的图层一并返回；默认 `false`。 */
  includeSubfolders?: boolean
}

export function listLayers(
  params: LayerListQuery = {},
  config?: AxiosRequestConfig,
): Promise<PageResult<GisLayer>> {
  return http.get<PageResult<GisLayer>>('/api/v1/admin/layers', {
    ...config,
    params: { ...config?.params, ...params },
  })
}

/** 语义化别名，与契约文档中的 `fetchLayers` 命名保持一致。 */
export const fetchLayers = listLayers

export function getLayer(id: number, config?: AxiosRequestConfig): Promise<GisLayer> {
  return http.get<GisLayer>(`/api/v1/admin/layers/${id}`, config)
}

export function createLayer(payload: SaveLayerRequest): Promise<GisLayer> {
  return http.post<GisLayer>('/api/v1/admin/layers', payload)
}

export function updateLayer(id: number, payload: SaveLayerRequest): Promise<GisLayer> {
  return http.put<GisLayer>(`/api/v1/admin/layers/${id}`, payload)
}

export interface BatchMoveLayersResult {
  moved: number
}

/** 批量移动图层到目标文件夹；`folderId` 为 null/0 表示移回根目录（未分类）。 */
export function moveLayers(
  ids: number[],
  folderId?: number | null,
): Promise<BatchMoveLayersResult> {
  return http.post<BatchMoveLayersResult>('/api/v1/admin/layers/move', {
    ids,
    folderId: folderId ?? null,
  })
}

export function deleteLayer(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/layers/${id}`)
}
