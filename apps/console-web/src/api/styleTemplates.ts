import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type {
  GisStyleTemplateSaveRequest,
  GisStyleTemplateView,
  StyleTemplateCategory,
  StyleTemplateGeometryType,
} from '@/types/domain'

export interface StyleTemplateListQuery {
  category?: StyleTemplateCategory
  geometryType?: StyleTemplateGeometryType
}

/** 查询系统内置与自定义样式模板列表。 */
export function listStyleTemplates(
  params: StyleTemplateListQuery = {},
  config?: AxiosRequestConfig,
): Promise<GisStyleTemplateView[]> {
  return http.get<GisStyleTemplateView[]>('/api/v1/admin/style-templates', {
    ...config,
    params: { ...config?.params, ...params },
  })
}

/** 创建自定义样式模板。 */
export function createStyleTemplate(
  payload: GisStyleTemplateSaveRequest,
  config?: AxiosRequestConfig,
): Promise<GisStyleTemplateView> {
  return http.post<GisStyleTemplateView>('/api/v1/admin/style-templates', payload, config)
}

/** 更新自定义样式模板。 */
export function updateStyleTemplate(
  id: number,
  payload: GisStyleTemplateSaveRequest,
  config?: AxiosRequestConfig,
): Promise<GisStyleTemplateView> {
  return http.put<GisStyleTemplateView>(`/api/v1/admin/style-templates/${id}`, payload, config)
}

/** 删除自定义样式模板（内置模板不可删除）。 */
export function deleteStyleTemplate(
  id: number,
  config?: AxiosRequestConfig,
): Promise<void> {
  return http.delete<void>(`/api/v1/admin/style-templates/${id}`, config)
}
