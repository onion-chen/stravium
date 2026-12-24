import type {
  FolderScope,
  GisFolderTreeNodeView,
  GisFolderTreeResponse,
} from '@/types/domain'

/** 逻辑文件夹选择值：null=全部，0=未分类，正整数=具体文件夹。 */
export type FolderSelection = number | null

/** `folderId=0` 是控制面约定的「未分类」筛选值。 */
export const UNCATEGORIZED_FOLDER_ID = 0

export const FOLDER_SCOPE_LABELS: Record<
  FolderScope,
  { panelTitle: string; itemLabel: string; rootLabel: string }
> = {
  dataset: { panelTitle: '数据集目录', itemLabel: '数据集', rootLabel: '根目录（未分类）' },
  layer: { panelTitle: '图层目录', itemLabel: '图层', rootLabel: '根目录（未分类）' },
}

export interface FlatFolderNode {
  node: GisFolderTreeNodeView
  depth: number
  /** 从根到当前节点的节点链，用于生成完整路径标签。 */
  path: GisFolderTreeNodeView[]
}

/** 深度优先展开目录树，保留层级与完整路径。 */
export function flattenFolderTree(
  tree: GisFolderTreeNodeView[] | null | undefined,
): FlatFolderNode[] {
  const result: FlatFolderNode[] = []
  const walk = (nodes: GisFolderTreeNodeView[], parents: GisFolderTreeNodeView[]) => {
    for (const node of nodes) {
      const path = [...parents, node]
      result.push({ node, depth: path.length, path })
      if (Array.isArray(node.children) && node.children.length > 0) {
        walk(node.children, path)
      }
    }
  }
  if (Array.isArray(tree)) walk(tree, [])
  return result
}

export function findFolderById(
  tree: GisFolderTreeNodeView[] | null | undefined,
  id: number,
): GisFolderTreeNodeView | null {
  if (!Array.isArray(tree) || !Number.isFinite(id)) return null
  for (const node of tree) {
    if (node.id === id) return node
    const child = findFolderById(node.children, id)
    if (child) return child
  }
  return null
}

/** 返回从根目录到目标文件夹的节点链；不存在时返回空数组。 */
export function findFolderPath(
  tree: GisFolderTreeNodeView[] | null | undefined,
  id: number,
): GisFolderTreeNodeView[] {
  if (!Array.isArray(tree) || !Number.isFinite(id)) return []
  for (const node of tree) {
    if (node.id === id) return [node]
    const childPath = findFolderPath(node.children, id)
    if (childPath.length > 0) return [node, ...childPath]
  }
  return []
}

/** 收集一个文件夹及其全部子孙文件夹 ID，用于移动时排除非法目标。 */
export function collectFolderSubtreeIds(
  tree: GisFolderTreeNodeView[] | null | undefined,
  rootId: number,
): Set<number> {
  const result = new Set<number>()
  const root = findFolderById(tree, rootId)
  if (!root) return result
  const walk = (node: GisFolderTreeNodeView) => {
    result.add(node.id)
    for (const child of node.children || []) walk(child)
  }
  walk(root)
  return result
}

export interface FolderSelectOption {
  label: string
  value: number
  depth: number
}

/**
 * 生成移动/归属下拉框选项：使用完整路径名，避免多级目录同名歧义。
 * excludeFolderId 会排除该文件夹及其全部子目录（不能移动到自身或子孙下）。
 */
export function buildFolderSelectOptions(
  tree: GisFolderTreeResponse | null | undefined,
  excludeFolderId?: number | null,
): FolderSelectOption[] {
  const excluded =
    excludeFolderId !== null && excludeFolderId !== undefined
      ? collectFolderSubtreeIds(tree?.tree, excludeFolderId)
      : new Set<number>()
  return flattenFolderTree(tree?.tree)
    .filter(({ node }) => !excluded.has(node.id))
    .map(({ node, depth, path }) => ({
      label: path.map((item) => item.name).join(' / '),
      value: node.id,
      depth,
    }))
}

export interface FolderBreadcrumbItem {
  key: string
  label: string
  targetFolderId: FolderSelection
  current: boolean
}

/** 生成列表上方的面包屑：全部 / 未分类或 全部 / 一级目录 / 二级目录。 */
export function buildFolderBreadcrumbs(
  tree: GisFolderTreeResponse | null | undefined,
  selection: FolderSelection,
): FolderBreadcrumbItem[] {
  const root: FolderBreadcrumbItem = {
    key: 'all',
    label: '全部',
    targetFolderId: null,
    current: selection === null,
  }
  if (selection === null) return [root]
  if (selection === UNCATEGORIZED_FOLDER_ID) {
    return [
      root,
      {
        key: 'uncategorized',
        label: '未分类',
        targetFolderId: UNCATEGORIZED_FOLDER_ID,
        current: true,
      },
    ]
  }
  const path = findFolderPath(tree?.tree, selection)
  if (path.length === 0) return [root]
  return [
    root,
    ...path.map((node, index) => ({
      key: `folder-${node.id}`,
      label: node.name,
      targetFolderId: node.id,
      current: index === path.length - 1,
    })),
  ]
}

export function folderSelectionLabel(
  tree: GisFolderTreeResponse | null | undefined,
  selection: FolderSelection,
): string {
  return buildFolderBreadcrumbs(tree, selection)
    .map((item) => item.label)
    .join(' / ')
}

/** 当前选择对应的文件夹名称（全部/未分类返回其固定名称，供上传目标提示等使用）。 */
export function selectedFolderName(
  tree: GisFolderTreeResponse | null | undefined,
  selection: FolderSelection,
): string {
  if (selection === null) return '全部'
  if (selection === UNCATEGORIZED_FOLDER_ID) return '未分类'
  return findFolderById(tree?.tree, selection)?.name ?? ''
}
