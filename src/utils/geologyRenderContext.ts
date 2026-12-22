import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { getLayer } from '@/api/layers'
import { listAllGeologyTextures, listGeologySchemes } from '@/api/geology'
import type {
  GeologyLayerOverride,
  GeologyManifest,
  GeologyRule,
  GeologyScheme,
  GeologyStyleConfig,
  GeologyTexture,
} from '@/types/geology'
import { hasValidStoredToken } from '@/utils/authStorage'
import {
  BUILTIN_FALLBACK_RULES,
  DEFAULT_GEOLOGY_STYLE,
  extractInlineRules,
  extractInlineStyle,
  isRecord,
  normalizeGeologyStyle,
  normalizeGeologyTexture,
} from '@/utils/geology'

export type GeologyContextSource = 'layer' | 'admin' | 'manifest' | 'api' | 'fallback'

export interface GeologyRenderContext {
  style: GeologyStyleConfig
  rules: GeologyRule[]
  texturesById: Map<number, GeologyTexture>
  scheme: GeologyScheme | null
  /** 方案规则来源：图层/方案接口/清单内联/内置兜底 */
  source: GeologyContextSource
  /** 给 UI 的说明（例如匿名公开浏览时使用内置兜底） */
  note: string
  /** 是否因为未登录 / 接口失败而使用内置纯色兜底 */
  usingFallback: boolean
}

function hasGeologyStyleShape(raw: unknown): boolean {
  if (!isRecord(raw)) return false
  return (
    'schemeId' in raw ||
    'scheme_id' in raw ||
    'displayMode' in raw ||
    'display_mode' in raw ||
    'verticalExaggeration' in raw ||
    'vertical_exaggeration' in raw ||
    'layerOverrides' in raw ||
    'layer_overrides' in raw
  )
}

function parseStyleJson(raw: string | null | undefined): GeologyStyleConfig | null {
  if (!raw) return null
  let parsed: unknown = raw
  if (typeof raw === 'string') {
    try {
      parsed = JSON.parse(raw)
    } catch {
      return null
    }
  }
  if (!hasGeologyStyleShape(parsed)) return null
  return normalizeGeologyStyle(parsed)
}

function extractManifestTextures(manifest: GeologyManifest | null): GeologyTexture[] {
  if (!manifest?.raw) return []
  const raw = manifest.raw
  const list = raw.textures ?? raw.textureLibrary ?? raw.texture_library
  if (Array.isArray(list)) return list.filter(isRecord).map(normalizeGeologyTexture)
  if (isRecord(list)) {
    return Object.values(list)
      .filter(isRecord)
      .map(normalizeGeologyTexture)
  }
  return []
}

function mergeTextures(...groups: GeologyTexture[][]): Map<number, GeologyTexture> {
  const merged = new Map<number, GeologyTexture>()
  for (const group of groups) {
    for (const texture of group) {
      if (Number.isFinite(texture.id) && !merged.has(texture.id)) merged.set(texture.id, texture)
    }
  }
  return merged
}

/**
 * 加载地质图层渲染所需的样式上下文（纯读取，不修改服务端）：
 * 1. 优先 `layer.styleJson`；缺失时（公开图层）在已登录情况下读取管理端图层详情补齐；
 * 2. 优先清单内联方案/规则（如处理器附带）；
 * 3. 已登录时读取方案库与贴图库，解析 schemeId / 默认方案与 textureId；
 * 4. 未登录或接口失败时回退内置「标准地质纯色方案」规则（贴图模式自动降级纯色）。
 *
 * 任何失败都不会抛出，渲染层仍可用兜底调色板完成渲染。
 */
export async function loadGeologyRenderContext(
  layer: WorkbenchLayerItem,
  manifest: GeologyManifest | null,
  signal?: AbortSignal,
): Promise<GeologyRenderContext> {
  let style: GeologyStyleConfig | null = parseStyleJson(layer.styleJson)
  let styleSource: GeologyContextSource = style ? 'layer' : 'manifest'
  let usingFallback = false
  let note = ''
  let scheme: GeologyScheme | null = null
  let rules: GeologyRule[] = []
  let textures: GeologyTexture[] = extractManifestTextures(manifest)

  // 清单内联样式（仅当图层未携带时采用）
  if (!style) {
    const inline = extractInlineStyle(manifest)
    if (inline) style = inline
  }

  const authenticated = hasValidStoredToken()

  // 公开图层视图不含 styleJson：已登录用户可读取管理端图层详情补齐（不泄露给未登录用户）
  if (!style && authenticated && typeof layer.id === 'number' && Number.isFinite(layer.id)) {
    try {
      const detail = await getLayer(layer.id, { silentError: true })
      const parsed = parseStyleJson(detail.styleJson)
      if (parsed) {
        style = parsed
        styleSource = 'admin'
      }
    } catch {
      // 无权限 / 旧后端 / 网络失败：继续走兜底
    }
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')

  if (!style) {
    style = { ...DEFAULT_GEOLOGY_STYLE, layerOverrides: {} }
    styleSource = 'manifest'
  }

  // 1) 清单内联规则优先（处理器可把最终生效方案写入 manifest）
  const inlineRules = extractInlineRules(manifest)
  if (inlineRules.length > 0) {
    rules = inlineRules
  }

  if (authenticated && (rules.length === 0 || style.schemeId !== null)) {
    try {
      const [schemes, textureList] = await Promise.all([
        listGeologySchemes(),
        listAllGeologyTextures(),
      ])
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      if (textureList.length > 0) textures = textureList
      if (style.schemeId !== null) {
        scheme = schemes.find((item) => item.id === style!.schemeId) ?? null
      }
      if (!scheme) {
        scheme = schemes.find((item) => item.isDefault) ?? schemes[0] ?? null
      }
      if (rules.length === 0 && scheme) {
        rules = scheme.rules
        if (styleSource !== 'admin' && styleSource !== 'layer') styleSource = 'api'
      }
    } catch {
      // 旧后端 / 权限不足 / 网络失败：走内置兜底
    }
  }

  if (rules.length === 0) {
    rules = BUILTIN_FALLBACK_RULES
    usingFallback = true
    if (!authenticated) {
      note = '未登录公开浏览：已使用内置地质纯色方案兜底；登录控制台后可读取自定义配色与贴图方案。'
    } else {
      note = '方案库暂不可用：已使用内置地质纯色方案兜底。'
    }
  }

  return {
    style,
    rules,
    texturesById: mergeTextures(textures),
    scheme,
    source: rules === BUILTIN_FALLBACK_RULES ? 'fallback' : scheme ? 'api' : styleSource,
    note,
    usingFallback,
  }
}

/** 应用图层样式覆盖到单层（供渲染层在上下文加载后调用）。 */
export function mergeOverride(
  target: Record<string, GeologyLayerOverride>,
  code: string,
  override: GeologyLayerOverride | null | undefined,
): Record<string, GeologyLayerOverride> {
  if (!override || !code) return target
  return { ...target, [code]: override }
}
