import { http } from '@/utils/http'
import type { AxiosRequestConfig } from 'axios'
import type { PageQuery, PageResult } from '@/types/api'
import type {
  GisLayer,
  GisLayerLegendView,
  GisLayerPreview,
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

/** 控制台内置「图层预览」目录查询参数（GET /api/v1/admin/layers/preview）。 */
export interface PreviewLayerListQuery {
  serviceType?: string
  visibility?: string
  /** 图层逻辑文件夹 ID；`0` 表示未分类，缺省表示全部目录。 */
  folderId?: number
  /** 是否包含子目录图层；控制面默认 `true`。 */
  includeSubfolders?: boolean
}

/**
 * 拉取图层预览目录（Bearer 鉴权，返回已启用的公开与私有图层，含 styleJson / folderId）。
 * 控制台内不再调用匿名 `/api/v1/open/layers`。
 */
export function listPreviewLayers(
  params: PreviewLayerListQuery = {},
  config?: AxiosRequestConfig,
): Promise<GisLayerPreview[]> {
  return http.get<GisLayerPreview[]>('/api/v1/admin/layers/preview', {
    ...config,
    params: { ...config?.params, ...params },
  })
}

export function getLayer(id: number, config?: AxiosRequestConfig): Promise<GisLayer> {
  return http.get<GisLayer>(`/api/v1/admin/layers/${id}`, config)
}

/** 获取图层自动图例（基于控制面已保存的样式配置生成）。 */
export function getLayerLegend(
  id: number,
  config?: AxiosRequestConfig,
): Promise<GisLayerLegendView> {
  return http.get<GisLayerLegendView>(`/api/v1/admin/layers/${id}/legend`, config)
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
