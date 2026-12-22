import { http } from '@/utils/http'
import type { AxiosRequestConfig } from 'axios'
import type { PageQuery, PageResult } from '@/types/api'
import type { GisLayer, LayerVisibility, SaveLayerRequest, ServiceType } from '@/types/domain'

export interface LayerListQuery extends PageQuery {
  serviceType?: ServiceType
  visibility?: LayerVisibility
  enabled?: boolean
}

export function listLayers(params: LayerListQuery = {}): Promise<PageResult<GisLayer>> {
  return http.get<PageResult<GisLayer>>('/api/v1/admin/layers', { params })
}

export function getLayer(id: number, config?: AxiosRequestConfig): Promise<GisLayer> {
  return http.get<GisLayer>(`/api/v1/admin/layers/${id}`, config)
}

export function createLayer(payload: SaveLayerRequest): Promise<GisLayer> {
  return http.post<GisLayer>('/api/v1/admin/layers', payload)
}

export function updateLayer(id: number, payload: SaveLayerRequest): Promise<GisLayer> {
  return http.put<GisLayer>(`/api/v1/admin/layers/${id}`, payload)
}

export function deleteLayer(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/layers/${id}`)
}
