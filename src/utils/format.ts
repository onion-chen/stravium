import type { BboxTuple } from '@/types/domain'
import { message } from './discrete'

export function formatDateTime(value?: string | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function formatBytes(bytes?: number | null): string {
  if (bytes == null || !Number.isFinite(bytes)) return '-'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let size = bytes / 1024
  let i = 0
  while (size >= 1024 && i < units.length - 1) {
    size /= 1024
    i++
  }
  return `${size.toFixed(size >= 10 ? 1 : 2)} ${units[i]}`
}

export function parseBbox(bbox?: BboxTuple | string | null): BboxTuple | null {
  if (!bbox) return null
  if (Array.isArray(bbox) && bbox.length === 4) {
    const nums = bbox.map((v) => Number(v))
    if (nums.every((n) => Number.isFinite(n))) {
      return nums as BboxTuple
    }
    return null
  }
  if (typeof bbox === 'string') {
    const trimmed = bbox.trim()
    if (!trimmed) return null
    try {
      const parsed = JSON.parse(trimmed)
      if (Array.isArray(parsed) && parsed.length === 4) {
        const nums = parsed.map((v) => Number(v))
        if (nums.every((n) => Number.isFinite(n))) {
          return nums as BboxTuple
        }
      }
    } catch {
      const parts = trimmed.split(',').map((s) => Number(s.trim()))
      if (parts.length === 4 && parts.every((n) => Number.isFinite(n))) {
        return parts as BboxTuple
      }
    }
  }
  return null
}

export function formatBbox(bbox?: BboxTuple | string | null): string {
  const parsed = parseBbox(bbox)
  if (!parsed) return '-'
  return parsed.map((n) => n.toFixed(4)).join(', ')
}

export function prettyJson(data: unknown): string {
  if (data == null || data === '') return '{}'
  if (typeof data === 'string') {
    try {
      return JSON.stringify(JSON.parse(data), null, 2)
    } catch {
      return data
    }
  }
  try {
    return JSON.stringify(data, null, 2)
  } catch {
    return String(data)
  }
}

export function parseScopes(scopes: string | null | undefined): string[] {
  if (!scopes) return []
  return scopes
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

/**
 * Extract vector attribute field names from dataset metaJson for layer labelField dropdown.
 */
export function extractMetaFields(metaJson?: Record<string, unknown> | string | null): string[] {
  if (!metaJson) return []
  let obj: Record<string, unknown> | null = null
  if (typeof metaJson === 'string') {
    try {
      obj = JSON.parse(metaJson)
    } catch {
      return []
    }
  } else {
    obj = metaJson
  }
  if (!obj || typeof obj !== 'object') return []

  const names = new Set<string>()
  const addFromCandidate = (candidate: unknown) => {
    if (Array.isArray(candidate)) {
      for (const item of candidate) {
        if (typeof item === 'string' && item.trim()) {
          names.add(item.trim())
        } else if (item && typeof item === 'object' && 'name' in item) {
          const n = (item as { name?: unknown }).name
          if (typeof n === 'string' && n.trim()) names.add(n.trim())
        }
      }
    } else if (candidate && typeof candidate === 'object') {
      for (const key of Object.keys(candidate as Record<string, unknown>)) {
        if (key.trim()) names.add(key.trim())
      }
    }
  }

  addFromCandidate(obj.fields)
  addFromCandidate(obj.columns)
  addFromCandidate(obj.properties)
  addFromCandidate(obj.schema)
  if (obj.layer && typeof obj.layer === 'object') {
    addFromCandidate((obj.layer as Record<string, unknown>).fields)
  }

  return Array.from(names)
}

export async function copyText(text: string, label = '已复制到剪贴板'): Promise<void> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = text
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.focus()
      textarea.select()
      document.execCommand('copy')
      document.body.removeChild(textarea)
    }
    message.success(label)
  } catch {
    message.error('复制失败，请手动选中文本复制')
  }
}

export function buildTileUrl(
  slug: string,
  styleVersion: number,
  serviceUrl?: string | null,
): string {
  const version = Number.isFinite(styleVersion) ? styleVersion : 1
  if (serviceUrl && serviceUrl.trim()) {
    const clean = serviceUrl.trim()
    if (clean.includes('{styleVersion}')) {
      return clean.replace('{styleVersion}', String(version))
    }
    if (/[?&]v=/.test(clean)) {
      return clean.replace(/([?&]v=)[^&]*/, `$1${version}`)
    }
    return `${clean}${clean.includes('?') ? '&' : '?'}v=${version}`
  }
  return `/tiles/${encodeURIComponent(slug)}/{z}/{x}/{y}.png?v=${version}`
}

export function toAbsoluteUrl(pathOrUrl: string): string {
  if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl
  return `${window.location.origin}${pathOrUrl.startsWith('/') ? '' : '/'}${pathOrUrl}`
}

export function buildWmsEndpointBase(wmsUrl?: string | null): string {
  return buildOgcEndpointBase(wmsUrl, '/ogc/wms')
}

/** 去掉 OGC 端点 URL 的查询串，得到可拼接参数的基地址。 */
export function buildOgcEndpointBase(
  endpointUrl?: string | null,
  fallback = '/ogc/wms',
): string {
  if (endpointUrl && endpointUrl.trim()) {
    const idx = endpointUrl.indexOf('?')
    return idx >= 0 ? endpointUrl.slice(0, idx) : endpointUrl.trim()
  }
  return fallback
}
