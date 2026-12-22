import { http } from '@/utils/http'
import type { CreateApiKeyRequest, CreateApiKeyResponse, GisApiKey } from '@/types/domain'

export function listApiKeys(): Promise<GisApiKey[]> {
  return http.get<GisApiKey[]>('/api/v1/admin/api-keys')
}

export function createApiKey(payload: CreateApiKeyRequest): Promise<CreateApiKeyResponse> {
  return http.post<CreateApiKeyResponse>('/api/v1/admin/api-keys', payload)
}

export function revokeApiKey(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/api-keys/${id}`)
}
