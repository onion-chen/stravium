import type {
  ApiKeyServiceFolderNode,
  ApiKeyServiceItem,
  ApiKeyServiceTreeResponse,
} from '@/types/domain'

export interface ApiKeyScopeSelection {
  folderIds: number[]
  layerIds: number[]
}

export interface ApiKeyScopeFolderRow {
  kind: 'folder'
  key: string
  folder: ApiKeyServiceFolderNode
  depth: number
  /** 当前文件夹（含全部子文件夹）下的服务总数。 */
  layerCount: number
  checked: boolean
  indeterminate: boolean
  /** 已被上级勾选的文件夹覆盖：此时复选框锁定为选中。 */
  covered: boolean
  hasChildren: boolean
  collapsed: boolean
}

export interface ApiKeyScopeLayerRow {
  kind: 'layer'
  key: string
  layer: ApiKeyServiceItem
  depth: number
  checked: boolean
  covered: boolean
  isPublic: boolean
}

export function isPublicScopeLayer(layer: ApiKeyServiceItem | null | undefined): boolean {
  return layer?.visibility === 'public'
}

export type ApiKeyScopeRow = ApiKeyScopeFolderRow | ApiKeyScopeLayerRow

interface ScopeTreeIndex {
  folders: Map<number, ApiKeyServiceFolderNode>
  /** 每个文件夹的全部上级文件夹 ID（不含自身）。 */
  folderAncestors: Map<number, number[]>
  layerById: Map<number, ApiKeyServiceItem>
  subtreeFolderIds: Map<number, Set<number>>
  subtreeLayerIds: Map<number, Set<number>>
  subtreeLayerCounts: Map<number, number>
}

function sortIds(ids: Iterable<number>): number[] {
  return Array.from(new Set(ids)).sort((a, b) => a - b)
}

function buildIndex(tree: ApiKeyServiceTreeResponse | null | undefined): ScopeTreeIndex {
  const folders = new Map<number, ApiKeyServiceFolderNode>()
  const folderAncestors = new Map<number, number[]>()
  const layerById = new Map<number, ApiKeyServiceItem>()
  const subtreeFolderIds = new Map<number, Set<number>>()
  const subtreeLayerIds = new Map<number, Set<number>>()
  const subtreeLayerCounts = new Map<number, number>()

  const walk = (node: ApiKeyServiceFolderNode, ancestors: number[]) => {
    folders.set(node.id, node)
    folderAncestors.set(node.id, ancestors)
    const folderSet = new Set<number>([node.id])
    const layerSet = new Set<number>()
    let layerCount = 0

    for (const layer of node.layers || []) {
      layerById.set(layer.id, layer)
      layerSet.add(layer.id)
      layerCount += 1
    }

    for (const child of node.children || []) {
      walk(child, [...ancestors, node.id])
      for (const id of subtreeFolderIds.get(child.id) || []) folderSet.add(id)
      for (const id of subtreeLayerIds.get(child.id) || []) layerSet.add(id)
      layerCount += subtreeLayerCounts.get(child.id) || 0
    }

    subtreeFolderIds.set(node.id, folderSet)
    subtreeLayerIds.set(node.id, layerSet)
    subtreeLayerCounts.set(node.id, layerCount)
  }

  for (const root of tree?.folders || []) walk(root, [])
  for (const layer of tree?.uncategorizedLayers || []) layerById.set(layer.id, layer)

  return {
    folders,
    folderAncestors,
    layerById,
    subtreeFolderIds,
    subtreeLayerIds,
    subtreeLayerCounts,
  }
}

/** 服务是否被选中的文件夹（或其上级文件夹）覆盖。 */
function isLayerCoveredByFolders(
  layer: ApiKeyServiceItem,
  folderIds: Set<number>,
  index: ScopeTreeIndex,
): boolean {
  if (layer.folderId === null || layer.folderId === undefined) return false
  if (folderIds.has(layer.folderId)) return true
  return (index.folderAncestors.get(layer.folderId) || []).some((id) => folderIds.has(id))
}

/**
 * 清洗授权选择：
 * - 丢弃服务树中已不存在的服务/文件夹；
 * - 已被上级文件夹覆盖的子文件夹、服务不再重复保留（避免冗余绑定）；
 * - 去重并排序。
 */
export function normalizeScopeSelection(
  tree: ApiKeyServiceTreeResponse | null | undefined,
  selection: Partial<ApiKeyScopeSelection> | null | undefined,
): ApiKeyScopeSelection {
  const index = buildIndex(tree)

  const wantedFolders = new Set<number>()
  for (const id of selection?.folderIds || []) {
    if (typeof id === 'number' && index.folders.has(id)) wantedFolders.add(id)
  }
  const folderSet = new Set<number>()
  for (const id of wantedFolders) {
    const coveredByAncestor = (index.folderAncestors.get(id) || []).some((ancestor) =>
      wantedFolders.has(ancestor),
    )
    if (!coveredByAncestor) folderSet.add(id)
  }

  const layerSet = new Set<number>()
  for (const id of selection?.layerIds || []) {
    const layer = index.layerById.get(id)
    if (!layer || isPublicScopeLayer(layer)) continue
    if (isLayerCoveredByFolders(layer, folderSet, index)) continue
    layerSet.add(id)
  }

  return {
    folderIds: sortIds(folderSet),
    layerIds: sortIds(layerSet),
  }
}

/** 当前选择实际能访问到的已发布服务数（始终计入全部公开服务，并与勾选的私有服务/文件夹子树去重）。 */
export function countEffectiveScopeLayers(
  tree: ApiKeyServiceTreeResponse | null | undefined,
  selection: Partial<ApiKeyScopeSelection> | null | undefined,
): number {
  const index = buildIndex(tree)
  const normalized = normalizeScopeSelection(tree, selection)
  const effectiveIds = new Set<number>()
  for (const [layerId, layer] of index.layerById) {
    if (isPublicScopeLayer(layer)) effectiveIds.add(layerId)
  }
  for (const layerId of normalized.layerIds) {
    if (index.layerById.has(layerId)) effectiveIds.add(layerId)
  }
  for (const folderId of normalized.folderIds) {
    for (const layerId of index.subtreeLayerIds.get(folderId) || []) {
      effectiveIds.add(layerId)
    }
  }
  return effectiveIds.size
}

/** 全部已发布服务数（用于「全部服务」模式展示）。 */
export function countAllScopeLayers(tree: ApiKeyServiceTreeResponse | null | undefined): number {
  if (!tree) return 0
  const actual = buildIndex(tree).layerById.size
  const reported =
    typeof tree.totalLayerCount === 'number' && Number.isFinite(tree.totalLayerCount)
      ? tree.totalLayerCount
      : 0
  return Math.max(actual, reported)
}

/**
 * 展开为可渲染的扁平行：文件夹行在前，展开后依次出现子文件夹与直属服务。
 * 已被勾选文件夹覆盖的节点仍照常展示，但状态为锁定选中。
 */
export function flattenScopeRows(
  tree: ApiKeyServiceTreeResponse | null | undefined,
  selection: Partial<ApiKeyScopeSelection> | null | undefined,
  collapsedIds?: Set<number> | null,
): ApiKeyScopeRow[] {
  const index = buildIndex(tree)
  const normalized = normalizeScopeSelection(tree, selection)
  const explicitFolders = new Set(normalized.folderIds)
  const explicitLayers = new Set(normalized.layerIds)
  const rows: ApiKeyScopeRow[] = []

  const walk = (node: ApiKeyServiceFolderNode, depth: number) => {
    const ancestors = index.folderAncestors.get(node.id) || []
    const covered = ancestors.some((id) => explicitFolders.has(id))
    const checked = covered || explicitFolders.has(node.id)

    let indeterminate = false
    if (!checked) {
      const subtreeFolders = index.subtreeFolderIds.get(node.id) || new Set<number>()
      for (const id of subtreeFolders) {
        if (id !== node.id && explicitFolders.has(id)) {
          indeterminate = true
          break
        }
      }
      if (!indeterminate) {
        const subtreeLayers = index.subtreeLayerIds.get(node.id) || new Set<number>()
        for (const id of subtreeLayers) {
          if (explicitLayers.has(id)) {
            indeterminate = true
            break
          }
        }
      }
    }

    const hasChildren =
      (node.children?.length || 0) + (node.layers?.length || 0) > 0
    const collapsed = hasChildren && Boolean(collapsedIds?.has(node.id))

    rows.push({
      kind: 'folder',
      key: `folder-${node.id}`,
      folder: node,
      depth,
      layerCount: index.subtreeLayerCounts.get(node.id) || 0,
      checked,
      indeterminate,
      covered,
      hasChildren,
      collapsed,
    })

    if (collapsed) return

    for (const child of node.children || []) walk(child, depth + 1)
    for (const layer of node.layers || []) {
      const layerCovered = isLayerCoveredByFolders(layer, explicitFolders, index)
      const isPublic = isPublicScopeLayer(layer)
      rows.push({
        kind: 'layer',
        key: `layer-${layer.id}`,
        layer,
        depth: depth + 1,
        checked: isPublic || layerCovered || explicitLayers.has(layer.id),
        covered: layerCovered,
        isPublic,
      })
    }
  }

  for (const root of tree?.folders || []) walk(root, 0)
  return rows
}

/**
 * 切换文件夹勾选：
 * - 勾选文件夹时，用该文件夹替换其下已单独勾选的服务/子文件夹（覆盖现有及后续新增）；
 * - 取消勾选只移除该文件夹本身（规范化后其下不会有显式勾选项）；
 * - 已被上级文件夹覆盖时忽略操作（界面应为禁用态）。
 */
export function toggleScopeFolder(
  tree: ApiKeyServiceTreeResponse | null | undefined,
  selection: Partial<ApiKeyScopeSelection> | null | undefined,
  folderId: number,
): ApiKeyScopeSelection {
  const index = buildIndex(tree)
  const normalized = normalizeScopeSelection(tree, selection)
  if (!index.folders.has(folderId)) return normalized

  const folderIds = new Set(normalized.folderIds)
  if ((index.folderAncestors.get(folderId) || []).some((id) => folderIds.has(id))) {
    return normalized
  }

  if (folderIds.has(folderId)) {
    folderIds.delete(folderId)
    return { folderIds: sortIds(folderIds), layerIds: normalized.layerIds }
  }

  const subtreeFolders = index.subtreeFolderIds.get(folderId) || new Set<number>([folderId])
  const subtreeLayers = index.subtreeLayerIds.get(folderId) || new Set<number>()
  const nextFolders = Array.from(folderIds).filter((id) => !subtreeFolders.has(id))
  nextFolders.push(folderId)
  const nextLayers = normalized.layerIds.filter((id) => !subtreeLayers.has(id))
  return { folderIds: sortIds(nextFolders), layerIds: sortIds(nextLayers) }
}

/** 切换单个服务勾选；服务已被勾选的文件夹覆盖时忽略操作（界面应为禁用态）。 */
export function toggleScopeLayer(
  tree: ApiKeyServiceTreeResponse | null | undefined,
  selection: Partial<ApiKeyScopeSelection> | null | undefined,
  layerId: number,
): ApiKeyScopeSelection {
  const index = buildIndex(tree)
  const normalized = normalizeScopeSelection(tree, selection)
  const layer = index.layerById.get(layerId)
  if (!layer || isPublicScopeLayer(layer)) return normalized

  const folderIds = new Set(normalized.folderIds)
  if (isLayerCoveredByFolders(layer, folderIds, index)) return normalized

  const layerIds = new Set(normalized.layerIds)
  if (layerIds.has(layerId)) layerIds.delete(layerId)
  else layerIds.add(layerId)
  return { folderIds: normalized.folderIds, layerIds: sortIds(layerIds) }
}
