import type { LocationQuery, LocationQueryRaw, RouteLocationRaw } from 'vue-router'

/**
 * 地质模型工作区页签 / 快捷入口间切换时保留的数据上下文：
 * - datasetId：保留当前地质数据集，进入建模向导可直接回显，返回数据集可自动打开详情；
 * - folderId：保留已选数据集目录，进入上传建模时默认归属该目录。
 * 其余一次性查询参数（如旧书签的来源标记）不跨页签携带。
 */
export const GEOLOGY_WORKSPACE_QUERY_KEYS = ['datasetId', 'folderId'] as const

export function geologyWorkspaceQuery(query: LocationQuery): LocationQueryRaw {
  const next: LocationQueryRaw = {}
  for (const key of GEOLOGY_WORKSPACE_QUERY_KEYS) {
    const raw = query[key]
    const value = Array.isArray(raw) ? raw[0] : raw
    if (typeof value === 'string' && value.trim()) next[key] = value.trim()
  }
  return next
}

export function geologyWorkspaceTarget(path: string, query: LocationQuery): RouteLocationRaw {
  return { path, query: geologyWorkspaceQuery(query) }
}
