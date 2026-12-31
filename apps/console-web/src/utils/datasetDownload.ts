import type { DatasetDownloadType, GisDataset } from '@/types/domain'

/**
 * 可直接下载的单文件处理结果扩展名。
 * 必须与控制面 GisDatasetServiceImpl.SINGLE_FILE_ARTIFACT_EXTENSIONS 保持一致；
 * 目录产物（如 terrain/123、models/123/tileset.json、geology/123）不在此列。
 */
export const SINGLE_FILE_ARTIFACT_EXTENSIONS = [
  '.tif',
  '.tiff',
  '.glb',
  '.gltf',
  '.obj',
  '.fbx',
  '.stl',
  '.ply',
  '.zip',
  '.geojson',
  '.gpkg',
  '.nc',
] as const

const SINGLE_FILE_ARTIFACT_EXTENSION_SET = new Set<string>(SINGLE_FILE_ARTIFACT_EXTENSIONS)

/** 与后端 extractSafeExtension 一致：取最后一个点后的字母数字扩展名（1–10 位）。 */
function extractSafeExtension(key?: string | null): string {
  const value = typeof key === 'string' ? key.trim().toLowerCase() : ''
  if (!value) return ''
  const dot = value.lastIndexOf('.')
  if (dot < 0 || dot === value.length - 1) return ''
  const ext = value.slice(dot + 1)
  return /^[a-z0-9]{1,10}$/.test(ext) ? `.${ext}` : ''
}

/** artifactKey 是否指向可直接下载的单文件处理结果。 */
export function isSingleFileArtifactKey(artifactKey?: string | null): boolean {
  return SINGLE_FILE_ARTIFACT_EXTENSION_SET.has(extractSafeExtension(artifactKey))
}

/** 当前数据集是否有可下载的原始文件。 */
export function datasetCanDownloadRaw(dataset: Pick<GisDataset, 'rawKey'>): boolean {
  return typeof dataset.rawKey === 'string' && dataset.rawKey.trim().length > 0
}

/** 当前数据集是否提供单文件处理结果下载。 */
export function datasetHasSingleFileArtifact(
  dataset: Pick<GisDataset, 'artifactKey'>,
): boolean {
  return isSingleFileArtifactKey(dataset.artifactKey)
}

/** 当前数据集是否至少有一种可下载文件。 */
export function datasetCanDownload(
  dataset: Pick<GisDataset, 'rawKey' | 'artifactKey'>,
): boolean {
  return datasetCanDownloadRaw(dataset) || datasetHasSingleFileArtifact(dataset)
}

/**
 * 推断兜底下载文件名：与后端 buildDownloadFilename 规则一致
 * （清洗非法字符，缺省 dataset-{id}，未带扩展名时补上 key 的安全扩展名）。
 */
export function inferDatasetDownloadFilename(
  dataset: Pick<GisDataset, 'id' | 'name' | 'rawKey' | 'artifactKey'>,
  type: DatasetDownloadType,
): string {
  const cleaned =
    typeof dataset.name === 'string'
      ? dataset.name.replace(/[\\/:*?"<>|\r\n]/g, '_').trim()
      : ''
  const base = cleaned || `dataset-${dataset.id}`
  const key = type === 'artifact' ? dataset.artifactKey : dataset.rawKey
  const ext = extractSafeExtension(key)
  if (!ext || base.toLowerCase().endsWith(ext)) return base
  return `${base}${ext}`
}

/** 预签名直链必须是可独立打开的绝对 http(s) 地址，否则回退后端代理下载。 */
export function isDirectDownloadUrl(url?: string | null): boolean {
  if (typeof url !== 'string' || !url.trim()) return false
  try {
    const parsed = new URL(url)
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') && Boolean(parsed.host)
  } catch {
    return false
  }
}

/**
 * 轻量探测预签名直链是否真的可取到文件（Range 0-0）：
 * - 2xx 且非 HTML → 可直链下载；
 * - 无 CORS、403/404、超时或返回登录 HTML → false，由调用方回退后端代理 Blob。
 * 不附带 Authorization，避免把控制台凭据发给对象存储。
 */
export async function probeDirectDownload(
  url: string,
  timeoutMs = 5000,
): Promise<boolean> {
  if (!isDirectDownloadUrl(url)) return false
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(url, {
      method: 'GET',
      headers: { Range: 'bytes=0-0' },
      signal: controller.signal,
      credentials: 'omit',
      cache: 'no-store',
    })
    const contentType = (response.headers.get('content-type') || '').toLowerCase()
    const usable = response.ok && !contentType.includes('text/html')
    try {
      await response.body?.cancel()
    } catch {
      // 探测已拿到响应头，取消残余 body 失败不影响结论
    }
    return usable
  } catch {
    return false
  } finally {
    window.clearTimeout(timer)
  }
}

/**
 * 识别被当作 200 文件返回的 JSON / HTML 错误页（如网关异常页），
 * 避免把错误内容保存成数据集文件。返回可展示的错误文案；正常文件返回 null。
 */
export async function detectDownloadBlobError(blob: Blob): Promise<string | null> {
  const contentType = (blob.type || '').toLowerCase()
  const isJson = contentType.includes('application/json') || contentType.includes('+json')
  const isHtml = contentType.includes('text/html')
  if (!isJson && !isHtml) return null
  if (isJson) {
    try {
      const parsed = JSON.parse(await blob.text()) as unknown
      if (parsed && typeof parsed === 'object' && 'message' in parsed) {
        const message = (parsed as { message?: unknown }).message
        if (typeof message === 'string' && message.trim()) return message.trim()
      }
    } catch {
      // 非法 JSON 仍按异常响应处理
    }
  }
  return '下载失败：服务返回了错误内容，请稍后重试'
}

/** 触发浏览器直接下载（预签名直链或 Blob URL）。 */
export function triggerDirectDownload(url: string, filename?: string): void {
  const anchor = document.createElement('a')
  anchor.href = url
  if (filename) anchor.download = filename
  anchor.rel = 'noopener noreferrer'
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  try {
    anchor.click()
  } finally {
    anchor.remove()
  }
}

/** 将 Blob 以指定文件名保存到本地。 */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob)
  try {
    triggerDirectDownload(objectUrl, filename)
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
  }
}
