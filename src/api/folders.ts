import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type {
  FolderScope,
  GisFolderTreeResponse,
  GisFolderView,
} from '@/types/domain'

export interface CreateFolderRequest {
  scope: FolderScope
  /** 父文件夹 ID；缺省/null 表示创建在根目录。 */
  parentId?: number | null
  name: string
  sortOrder?: number
}

export interface UpdateFolderRequest {
  name?: string
  /** 移动到指定父文件夹；传 0 或配合 moveToRoot=true 表示移至根目录。 */
  parentId?: number | null
  moveToRoot?: boolean
  sortOrder?: number
}

/** 获取指定作用域（数据集 / 图层）的完整逻辑文件夹树。 */
export function fetchFolderTree(
  scope: FolderScope,
  config?: AxiosRequestConfig,
): Promise<GisFolderTreeResponse> {
  return http.get<GisFolderTreeResponse>('/api/v1/admin/folders/tree', {
    ...config,
    params: { ...config?.params, scope },
  })
}

export function createFolder(payload: CreateFolderRequest): Promise<GisFolderView> {
  return http.post<GisFolderView>('/api/v1/admin/folders', payload)
}

/**
 * 更新文件夹（重命名 / 移动）。
 * `scope` 可选：调用方已知作用域时直接透传为查询参数，不传仍兼容旧控制面。
 */
export function updateFolder(
  id: number,
  payload: UpdateFolderRequest,
  scope?: FolderScope,
  config?: AxiosRequestConfig,
): Promise<GisFolderView> {
  const params = scope ? { ...(config?.params as Record<string, unknown> | undefined), scope } : config?.params
  return http.patch<GisFolderView>(`/api/v1/admin/folders/${id}`, payload, {
    ...config,
    ...(params ? { params } : {}),
  })
}

/**
 * 删除空文件夹。
 * 非空目录由后端返回 `40901`；调用方可通过 config.silentError 关闭默认 toast 后自行展示后端提示。
 * `scope` 可选：调用方已知作用域时直接透传为查询参数，不传仍兼容旧控制面。
 */
export function deleteFolder(
  id: number,
  config?: AxiosRequestConfig,
  scope?: FolderScope,
): Promise<void>
export function deleteFolder(
  id: number,
  scope: FolderScope,
  config?: AxiosRequestConfig,
): Promise<void>
export function deleteFolder(
  id: number,
  arg1?: AxiosRequestConfig | FolderScope,
  arg2?: FolderScope | AxiosRequestConfig,
): Promise<void> {
  let resolvedConfig: AxiosRequestConfig | undefined
  let resolvedScope: FolderScope | undefined
  if (typeof arg1 === 'string') {
    resolvedScope = arg1
    resolvedConfig = typeof arg2 === 'object' && arg2 !== null ? (arg2 as AxiosRequestConfig) : undefined
  } else {
    resolvedConfig = arg1
    resolvedScope = typeof arg2 === 'string' ? arg2 : undefined
  }
  const params = resolvedScope
    ? { ...(resolvedConfig?.params as Record<string, unknown> | undefined), scope: resolvedScope }
    : resolvedConfig?.params
  return http.delete<void>(`/api/v1/admin/folders/${id}`, {
    ...resolvedConfig,
    ...(params ? { params } : {}),
  })
}
