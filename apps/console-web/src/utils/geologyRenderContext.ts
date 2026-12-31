import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { listAllGeologyTextures, listGeologySchemes } from '@/api/geology'
import type {
  GeologyLayerOverride,
  GeologyManifest,
  GeologyRule,
  GeologyScheme,
  GeologyStyleConfig,
  GeologyTexture,
} from '@/types/geology'
import {
  BUILTIN_FALLBACK_RULES,
  DEFAULT_GEOLOGY_STYLE,
  extractInlineRules,
  extractInlineStyle,
  isRecord,
  normalizeGeologyStyle,
  normalizeGeologyTexture,
} from '@/utils/geology'

export type GeologyContextSource = 'layer' | 'manifest' | 'api' | 'fallback'

export interface GeologyRenderContext {
  style: GeologyStyleConfig
  rules: GeologyRule[]
  texturesById: Map<number, GeologyTexture>
  scheme: GeologyScheme | null
  /** 方案规则来源：图层/方案接口/清单内联/内置兜底 */
  source: GeologyContextSource
  /** 给 UI 的说明（例如配色方案暂不可用时使用内置兜底） */
  note: string
  /** 是否因为方案暂不可用而使用内置纯色兜底 */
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

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
}

/**
 * 加载地质图层渲染所需的样式上下文（纯读取，不修改服务端）：
 * 1. 优先直接消费 `layer.styleJson`；缺失时读取清单内联样式；
 * 2. 优先使用清单内联规则（如处理器附带）；
 * 3. 读取方案库与贴图库，解析 schemeId / 默认方案与 textureId；
 * 4. 没有任何可用规则时回退内置「标准地质纯色方案」规则（贴图模式自动降级纯色）。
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

  // 清单内联样式（仅当图层未携带 styleJson 时采用）
  if (!style) {
    const inline = extractInlineStyle(manifest)
    if (inline) {
      style = inline
      styleSource = 'manifest'
    }
  }
  throwIfAborted(signal)

  if (!style) {
    style = { ...DEFAULT_GEOLOGY_STYLE, layerOverrides: {} }
    styleSource = 'manifest'
  }

  // 清单内联规则优先（处理器可把最终生效方案写入 manifest）
  const inlineRules = extractInlineRules(manifest)
  if (inlineRules.length > 0) {
    rules = inlineRules
  }

  // 方案库 / 贴图库：控制台始终处于登录态，接口失败时再走内置兜底
  try {
    const [schemes, textureList] = await Promise.all([
      listGeologySchemes(),
      listAllGeologyTextures(),
    ])
    throwIfAborted(signal)
    if (textureList.length > 0) textures = textureList
    if (style.schemeId !== null) {
      scheme = schemes.find((item) => item.id === style!.schemeId) ?? null
    }
    if (!scheme) {
      scheme = schemes.find((item) => item.isDefault) ?? schemes[0] ?? null
    }
    if (rules.length === 0 && scheme) {
      rules = scheme.rules
      if (styleSource !== 'layer') styleSource = 'api'
    }
  } catch (caught) {
    if (caught instanceof Error && caught.name === 'AbortError') throw caught
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    // 旧后端 / 网络失败：继续走内置兜底
  }

  if (rules.length === 0) {
    rules = BUILTIN_FALLBACK_RULES
    usingFallback = true
    note = '配色方案暂不可用：已使用内置地质纯色方案兜底。'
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
