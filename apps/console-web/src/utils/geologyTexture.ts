import type { GeologyFillMode, GeologyTexture } from '@/types/geology'
import { isHexColor, normalizeHexColor } from '@/utils/geology'
import { layerFetch } from '@/utils/layerAuth'

/** 将贴图记录解析为可直接用于 `<img>` / 预览的地址（不访问网络）。 */
export function resolveGeologyTexturePreviewUrl(
  texture: GeologyTexture | null | undefined,
  tintColor?: string | null,
): string {
  if (!texture) return ''
  if (texture.previewUrl && texture.previewUrl.trim()) return texture.previewUrl.trim()
  if (texture.objectKey && texture.objectKey.trim()) {
    return `/styles/${texture.objectKey.replace(/^\/+/, '')}`
  }
  if (texture.svgPattern && texture.svgPattern.trim()) {
    return tintColor && isHexColor(tintColor)
      ? buildTintedSvgDataUrl(texture.svgPattern, tintColor)
      : svgToDataUrl(texture.svgPattern)
  }
  return ''
}

export function svgToDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg.trim())}`
}

/** 在 SVG 图案下垫一层底色，用于 `tinted_texture` 的内置花纹（底色 + 花纹）。 */
export function buildTintedSvgDataUrl(svg: string, color: string): string {
  const safeColor = normalizeHexColor(color, '#C8A97E')
  const trimmed = svg.trim()
  const openEnd = trimmed.indexOf('>')
  if (openEnd < 0) return svgToDataUrl(trimmed)
  const background = `<rect x="0" y="0" width="100%" height="100%" fill="${safeColor}"/>`
  const injected = `${trimmed.slice(0, openEnd + 1)}${background}${trimmed.slice(openEnd + 1)}`
  return svgToDataUrl(injected)
}

function loadImage(url: string, signal?: AbortSignal): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const image = new Image()
    image.crossOrigin = 'anonymous'
    image.decoding = 'async'
    const cleanup = () => {
      image.onload = null
      image.onerror = null
      signal?.removeEventListener('abort', onAbort)
    }
    const onAbort = () => {
      cleanup()
      reject(new DOMException('Aborted', 'AbortError'))
    }
    image.onload = () => {
      cleanup()
      resolve(image)
    }
    image.onerror = () => {
      cleanup()
      reject(new Error('贴图图片无法解析，请更换图片后重试'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
    image.src = url
  })
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('贴图文件读取失败，请重试'))
    reader.readAsDataURL(blob)
  })
}

function absoluteTextureUrl(texture: GeologyTexture): string {
  if (texture.previewUrl && texture.previewUrl.trim()) return texture.previewUrl.trim()
  if (texture.objectKey && texture.objectKey.trim()) {
    return `/styles/${texture.objectKey.replace(/^\/+/, '')}`
  }
  return ''
}

/** 下载并校验贴图文件，返回同源 data URL（避免 CORS / taint / 加载失败无感知）。 */
async function fetchTextureDataUrl(texture: GeologyTexture, signal?: AbortSignal): Promise<string> {
  const url = absoluteTextureUrl(texture)
  if (!url) throw new Error('贴图文件缺失，请重新上传贴图')
  const response = await layerFetch(url, {
    signal,
    cache: 'no-store',
    headers: { Accept: 'image/*' },
  })
  if (!response.ok) throw new Error(`贴图文件加载失败（HTTP ${response.status}）`)
  const blob = await response.blob()
  if (!blob.size) throw new Error('贴图文件为空，请重新选择文件')
  const dataUrl = await blobToDataUrl(blob)
  // 预解码，确保后续 WebGL 上传 / canvas 合成不会因坏图失败
  await loadImage(dataUrl, signal)
  return dataUrl
}

const textureCache = new Map<string, Promise<string>>()

function cacheKey(texture: GeologyTexture, fillMode: GeologyFillMode, color: string): string {
  return [
    texture.id,
    texture.code,
    fillMode,
    color,
    texture.previewUrl || '',
    texture.objectKey || '',
    texture.svgPattern?.length || 0,
  ].join('|')
}

async function buildPreparedTexture(
  texture: GeologyTexture,
  fillMode: GeologyFillMode,
  baseColor: string,
  signal?: AbortSignal,
): Promise<string> {
  if (fillMode === 'texture') {
    if (texture.svgPattern && !texture.previewUrl && !texture.objectKey) {
      return svgToDataUrl(texture.svgPattern)
    }
    return fetchTextureDataUrl(texture, signal)
  }
  if (fillMode !== 'tinted_texture') throw new Error('当前为纯色模式，无需加载贴图')

  // tinted_texture：底色 + 花纹蒙版
  if (texture.svgPattern && !texture.previewUrl && !texture.objectKey) {
    return buildTintedSvgDataUrl(texture.svgPattern, baseColor)
  }
  const sourceDataUrl = await fetchTextureDataUrl(texture, signal)
  const image = await loadImage(sourceDataUrl, signal)
  const width = Math.max(1, Math.min(256, image.naturalWidth || image.width || 128))
  const height = Math.max(1, Math.min(256, image.naturalHeight || image.height || 128))
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d')
  if (!context) throw new Error('无法处理贴图，请刷新页面后重试')
  context.fillStyle = normalizeHexColor(baseColor, '#C8A97E')
  context.fillRect(0, 0, width, height)

  // 判断蒙版是否含透明像素：透明花纹直接叠加；不透明灰度蒙版用 multiply 与底色相乘。
  let transparent = true
  try {
    const probe = document.createElement('canvas')
    probe.width = width
    probe.height = height
    const probeContext = probe.getContext('2d')
    if (probeContext) {
      probeContext.drawImage(image, 0, 0, width, height)
      const data = probeContext.getImageData(0, 0, width, height).data
      transparent = false
      for (let i = 3; i < data.length; i += 4) {
        if (data[i] < 250) {
          transparent = true
          break
        }
      }
    }
  } catch {
    transparent = true
  }
  if (transparent) {
    context.globalCompositeOperation = 'source-over'
    context.drawImage(image, 0, 0, width, height)
  } else {
    context.globalCompositeOperation = 'multiply'
    context.drawImage(image, 0, 0, width, height)
    context.globalCompositeOperation = 'source-over'
  }
  return canvas.toDataURL('image/png')
}

/**
 * 准备可用于 Three.js / Cesium 的贴图 data URL：
 * - `texture`：成品彩色贴图（或 SVG 花纹）；
 * - `tinted_texture`：底色 + 灰度/透明花纹蒙版合成；
 * - 文件缺失 / 网络失败 / 坏图 → reject，由渲染层自动降级纯色。
 */
export async function prepareGeologyTextureUrl(
  texture: GeologyTexture,
  fillMode: GeologyFillMode,
  baseColor: string,
  signal?: AbortSignal,
): Promise<string> {
  if (fillMode === 'solid') throw new Error('当前为纯色模式，无需加载贴图')
  const color = normalizeHexColor(baseColor, '#C8A97E')
  const key = cacheKey(texture, fillMode, color)
  let task = textureCache.get(key)
  if (!task) {
    task = buildPreparedTexture(texture, fillMode, color, signal)
    textureCache.set(key, task)
    // 失败结果不缓存，便于用户修正/重试
    task.catch(() => {
      if (textureCache.get(key) === task) textureCache.delete(key)
    })
    if (textureCache.size > 120) {
      const oldest = textureCache.keys().next().value
      if (oldest) textureCache.delete(oldest)
    }
  }
  try {
    return await task
  } catch (error) {
    // 若缓存任务被 abort，下一次调用重新发起
    if (textureCache.get(key) === task) textureCache.delete(key)
    throw error
  }
}

export function clearGeologyTextureCache(): void {
  textureCache.clear()
}
