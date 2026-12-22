import { http } from '@/utils/http'
import type { OpenGisLayer } from '@/types/domain'

export function listOpenLayers(): Promise<OpenGisLayer[]> {
  return http.get<OpenGisLayer[]>('/api/v1/open/layers', {
    skipAuth: true,
    silentError: true,
  })
}
