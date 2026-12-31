import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type {
  ApiKeyServiceTreeResponse,
  CreateApiKeyRequest,
  CreateApiKeyResponse,
  GisApiKey,
  UpdateApiKeyRequest,
} from '@/types/domain'

function uniqueIds(ids: unknown): number[] {
  if (!Array.isArray(ids)) return []
  return Array.from(
    new Set(ids.filter((id): id is number => typeof id === 'number' && Number.isFinite(id))),
  )
}

/** 兼容旧控制面响应：缺少授权字段时按「全部服务」回显，避免误显示为无权限。 */
function normalizeApiKey(raw: GisApiKey): GisApiKey {
  const allLayers = typeof raw.allLayers === 'boolean' ? raw.allLayers : true
  const layerIds = allLayers ? [] : uniqueIds(raw.layerIds)
  const folderIds = allLayers ? [] : uniqueIds(raw.folderIds)
  const authorizedLayerCount =
    typeof raw.authorizedLayerCount === 'number' && Number.isFinite(raw.authorizedLayerCount)
      ? raw.authorizedLayerCount
      : layerIds.length
  return {
    ...raw,
    allLayers,
    layerIds,
    folderIds,
    authorizedLayerCount,
  }
}

function normalizeServiceTree(raw: ApiKeyServiceTreeResponse): ApiKeyServiceTreeResponse {
  return {
    totalLayerCount:
      typeof raw.totalLayerCount === 'number' && Number.isFinite(raw.totalLayerCount)
        ? raw.totalLayerCount
        : 0,
    folders: Array.isArray(raw.folders) ? raw.folders : [],
    uncategorizedLayers: Array.isArray(raw.uncategorizedLayers) ? raw.uncategorizedLayers : [],
  }
}

export async function listApiKeys(): Promise<GisApiKey[]> {
  const rows = await http.get<GisApiKey[]>('/api/v1/admin/api-keys')
  return Array.isArray(rows) ? rows.map(normalizeApiKey) : []
}

/** 拉取按图层逻辑文件夹组织的已发布服务树与未分类服务。 */
export async function getApiKeyServiceTree(
  config?: AxiosRequestConfig,
): Promise<ApiKeyServiceTreeResponse> {
  const res = await http.get<ApiKeyServiceTreeResponse>(
    '/api/v1/admin/api-keys/service-tree',
    config,
  )
  return normalizeServiceTree(res)
}

/** 读取单个密钥详情，用于编辑弹窗回显授权服务与文件夹。 */
export async function getApiKey(id: number, config?: AxiosRequestConfig): Promise<GisApiKey> {
  const res = await http.get<GisApiKey>(`/api/v1/admin/api-keys/${id}`, config)
  return normalizeApiKey(res)
}

export async function createApiKey(payload: CreateApiKeyRequest): Promise<CreateApiKeyResponse> {
  const res = await http.post<CreateApiKeyResponse>('/api/v1/admin/api-keys', payload)
  return {
    ...res,
    allLayers: typeof res.allLayers === 'boolean' ? res.allLayers : payload.allLayers,
    layerIds: Array.isArray(res.layerIds)
      ? uniqueIds(res.layerIds)
      : payload.allLayers
        ? []
        : uniqueIds(payload.layerIds),
    folderIds: Array.isArray(res.folderIds)
      ? uniqueIds(res.folderIds)
      : payload.allLayers
        ? []
        : uniqueIds(payload.folderIds),
  }
}

/** 编辑名称、权限范围、过期时间与授权服务/文件夹。 */
export async function updateApiKey(
  id: number,
  payload: UpdateApiKeyRequest,
): Promise<GisApiKey> {
  const res = await http.put<GisApiKey>(`/api/v1/admin/api-keys/${id}`, payload)
  return normalizeApiKey(res)
}

export function revokeApiKey(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/api-keys/${id}`)
}
