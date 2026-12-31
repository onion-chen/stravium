import type { InputHTMLAttributes } from 'vue'
import { ApiError } from '@/types/api'
import type {
  GeologyFillMode,
  GeologyRule,
  GeologyTexture,
  GeologyTextureType,
} from '@/types/geology'
import { BUILTIN_FALLBACK_RULES, isHexColor, normalizeHexColor } from '@/utils/geology'

/* -------------------------------------------------------------------------- */
/* 常量与选项                                                                   */
/* -------------------------------------------------------------------------- */

export const MAX_SCHEME_NAME_LENGTH = 128
export const MAX_SCHEME_DESCRIPTION_LENGTH = 1000
export const MAX_TEXTURE_NAME_LENGTH = 128
export const MAX_TEXTURE_LITHOLOGY_LENGTH = 64
export const DEFAULT_RULE_COLOR = '#C8A97E'
export const DEFAULT_RULE_UV_SCALE = 1
export const DEFAULT_RULE_OPACITY = 1
export const DEFAULT_RULE_ROUGHNESS = 0.85
export const TEXTURE_ACCEPT = '.png,.webp,.jpg,.jpeg,.svg'
export const TEXTURE_EXTENSIONS = ['png', 'webp', 'jpg', 'jpeg', 'svg']
export const MAX_TEXTURE_FILE_BYTES = 10 * 1024 * 1024
/** 与后端 `GisGeologyTextureServiceImpl.CODE_PATTERN` 保持一致。 */
export const TEXTURE_CODE_PATTERN = /^[a-z0-9][a-z0-9_-]{1,63}$/
export const textureCodeHelp =
  '编码须为 2–64 位，仅支持小写字母、数字、短横线（-）与下划线（_），且以字母或数字开头。'
/** 与后端 `GisGeologySchemeServiceImpl.HEX_COLOR_PATTERN` 保持一致（#RGB / #RRGGBB）。 */
export const HEX_COLOR_PATTERN = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/
const KEYWORD_SPLIT_PATTERN = /[,，;；、\n\r]+/

export const FILL_MODES: GeologyFillMode[] = ['solid', 'texture', 'tinted_texture']
export const TEXTURE_TYPES: GeologyTextureType[] = ['color_texture', 'pattern_mask']

export const FILL_MODE_LABELS: Record<GeologyFillMode, string> = {
  solid: '纯色',
  texture: '成品贴图',
  tinted_texture: '底色+花纹',
}

export const FILL_MODE_OPTIONS: Array<{ label: string; value: GeologyFillMode }> = [
  { label: '纯色 solid', value: 'solid' },
  { label: '成品贴图 texture', value: 'texture' },
  { label: '底色+花纹 tinted_texture', value: 'tinted_texture' },
]

export const TEXTURE_TYPE_LABELS: Record<GeologyTextureType, string> = {
  color_texture: '成品贴图',
  pattern_mask: '花纹蒙版',
}

export const TEXTURE_TYPE_OPTIONS: Array<{ label: string; value: GeologyTextureType }> = [
  { label: '成品贴图 color_texture', value: 'color_texture' },
  { label: '花纹蒙版 pattern_mask', value: 'pattern_mask' },
]

export interface LithologyChoice {
  value: string
  /** 中文岩性名（内置 19 种来自内置方案关键词首项）。 */
  zh: string
  label: string
}

/** 内置 19 种岩性编码（顺序与后端 V8 种子数据一致）。 */
export const BUILTIN_LITHOLOGY_CHOICES: LithologyChoice[] = BUILTIN_FALLBACK_RULES.reduce<
  LithologyChoice[]
>((list, rule) => {
  const code = rule.lithologyCode
  if (!code) return list
  const zh = rule.matchKeywords[0] ?? code
  list.push({ value: code, zh, label: `${code} · ${zh}` })
  return list
}, [])

/** 在 19 种内置岩性之外，补充贴图库 / 当前筛选中出现的自定义编码。 */
export function buildLithologyChoices(
  extraCodes: Array<string | null | undefined> = [],
): LithologyChoice[] {
  const result = [...BUILTIN_LITHOLOGY_CHOICES]
  const seen = new Set(result.map((item) => item.value))
  for (const raw of extraCodes) {
    const code = (raw ?? '').trim()
    if (!code || seen.has(code)) continue
    seen.add(code)
    result.push({ value: code, zh: code, label: `${code} · 自定义` })
  }
  return result
}

export function lithologySelectOptions(
  extraCodes: Array<string | null | undefined> = [],
): Array<{ label: string; value: string }> {
  return buildLithologyChoices(extraCodes).map((item) => ({ label: item.label, value: item.value }))
}

export function lithologyZh(code: string | null | undefined): string {
  const value = (code ?? '').trim()
  if (!value) return ''
  return BUILTIN_LITHOLOGY_CHOICES.find((item) => item.value === value)?.zh ?? value
}

export function fillModeLabel(mode: GeologyFillMode | string | null | undefined): string {
  if (mode === 'texture' || mode === 'tinted_texture' || mode === 'solid') {
    return FILL_MODE_LABELS[mode]
  }
  return String(mode ?? '')
}

export function textureTypeLabel(type: GeologyTextureType | string | null | undefined): string {
  if (type === 'color_texture' || type === 'pattern_mask') return TEXTURE_TYPE_LABELS[type]
  return String(type ?? '')
}

/** 按 fillMode 给出推荐贴图类型；solid 无推荐。 */
export function recommendedTextureType(fillMode: GeologyFillMode): GeologyTextureType | null {
  if (fillMode === 'texture') return 'color_texture'
  if (fillMode === 'tinted_texture') return 'pattern_mask'
  return null
}

/* -------------------------------------------------------------------------- */
/* 规则 / 贴图状态                                                              */
/* -------------------------------------------------------------------------- */

export function textureHasVisual(texture: GeologyTexture | null | undefined): boolean {
  if (!texture) return false
  return Boolean(
    texture.previewUrl?.trim() || texture.objectKey?.trim() || texture.svgPattern?.trim(),
  )
}

export function ruleUsesTexture(
  rule: Pick<GeologyRule, 'fillMode'> | Pick<RuleDraft, 'fillMode'>,
): boolean {
  return rule.fillMode !== 'solid'
}

/** 规则预览所用的贴图状态：solid（无需贴图）/ ok（可预览）/ missing（需回退纯色）。 */
export function ruleTextureState(
  rule: Pick<GeologyRule, 'fillMode' | 'textureId'> | Pick<RuleDraft, 'fillMode' | 'textureId'>,
  texture: GeologyTexture | null | undefined,
): 'solid' | 'ok' | 'missing' {
  if (rule.fillMode === 'solid') return 'solid'
  return textureHasVisual(texture) ? 'ok' : 'missing'
}

/** 填充模式与已选贴图类型不一致（仍允许保存/渲染，仅提示确认）。 */
export function ruleTextureMismatch(
  rule: Pick<GeologyRule, 'fillMode'> | Pick<RuleDraft, 'fillMode'>,
  texture: GeologyTexture | null | undefined,
): boolean {
  if (!texture || rule.fillMode === 'solid') return false
  const recommended = recommendedTextureType(rule.fillMode)
  return recommended !== null && texture.textureType !== recommended
}

export function textureOptionLabel(texture: GeologyTexture): string {
  return `${texture.name} · ${texture.code}（${textureTypeLabel(texture.textureType)}）`
}

/* -------------------------------------------------------------------------- */
/* 文本 / 数值 / 颜色                                                           */
/* -------------------------------------------------------------------------- */

export function isValidHexColor(value: string): boolean {
  return HEX_COLOR_PATTERN.test(value.trim())
}

/** 预览时使用的安全颜色（允许用户输入尚未完成的 hex，不抛错）。 */
export function safeRuleColor(value: string | null | undefined): string {
  if (typeof value === 'string' && isHexColor(value)) return normalizeHexColor(value)
  return DEFAULT_RULE_COLOR
}

/** 与后端 normalizeKeywords 对齐：支持英文/中文逗号、分号、顿号与换行，去空去重。 */
export function parseKeywords(value: string): string[] {
  const result: string[] = []
  const seen = new Set<string>()
  for (const part of value.split(KEYWORD_SPLIT_PATTERN)) {
    const keyword = part.trim()
    if (!keyword || seen.has(keyword)) continue
    seen.add(keyword)
    result.push(keyword)
  }
  return result
}

export function formatDecimal(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return String(Number(value.toFixed(digits)))
}

export function formatUvScale(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `×${formatDecimal(value, 3)}`
}

/** 规则匹配条件摘要：`地层 Q4ml · 岩性 clay · 关键词 黏土、粘土`。 */
export function ruleMatchSummary(
  rule: Pick<GeologyRule, 'stratumCode' | 'lithologyCode' | 'matchKeywords'>,
): string {
  const parts: string[] = []
  if (rule.stratumCode?.trim()) parts.push(`地层 ${rule.stratumCode.trim()}`)
  if (rule.lithologyCode?.trim()) parts.push(`岩性 ${rule.lithologyCode.trim()}`)
  if (rule.matchKeywords.length > 0) parts.push(`关键词 ${rule.matchKeywords.join('、')}`)
  return parts.length > 0 ? parts.join(' · ') : '未设置匹配条件'
}

/** 方案内各填充模式数量摘要：`纯色 16 · 底色+花纹 3`。 */
export function schemeFillSummary(
  rules: Array<Pick<GeologyRule, 'fillMode'>> | null | undefined,
): string {
  const list = rules ?? []
  if (list.length === 0) return '暂无规则'
  const counts: Record<GeologyFillMode, number> = { solid: 0, texture: 0, tinted_texture: 0 }
  for (const rule of list) {
    if (rule.fillMode in counts) counts[rule.fillMode] += 1
  }
  const parts: string[] = []
  if (counts.solid > 0) parts.push(`纯色 ${counts.solid}`)
  if (counts.texture > 0) parts.push(`成品贴图 ${counts.texture}`)
  if (counts.tinted_texture > 0) parts.push(`底色+花纹 ${counts.tinted_texture}`)
  return parts.join(' · ')
}

export function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return error.message.trim() || fallback
  if (error instanceof Error) return error.message.trim() || fallback
  if (typeof error === 'string' && error.trim()) return error.trim()
  return fallback
}

/** 更新贴图文件后给 previewUrl 追加版本号，避免浏览器继续展示同 URL 的旧缓存图。 */
export function appendCacheBust(url: string | null | undefined, version: number): string | null {
  if (!url) return url ?? null
  if (/^(data:|blob:)/i.test(url)) return url
  return `${url}${url.includes('?') ? '&' : '?'}v=${version}`
}

/* -------------------------------------------------------------------------- */
/* 贴图文件校验                                                                 */
/* -------------------------------------------------------------------------- */

export function fileExtension(name: string): string {
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : ''
}

export function isSvgFileName(name: string): boolean {
  return fileExtension(name) === 'svg'
}

/** 贴图文件扩展名 / 大小 / MIME 校验；通过返回空字符串。 */
export function validateTextureFile(file: File): string {
  if (!file.name.trim()) return '请选择有效的贴图文件'
  if (file.size === 0) return '贴图文件为空，请重新选择'
  if (file.size > MAX_TEXTURE_FILE_BYTES) return '贴图文件大小不能超过 10MB'
  if (!TEXTURE_EXTENSIONS.includes(fileExtension(file.name))) {
    return '仅支持 png / webp / jpg / jpeg / svg 格式的贴图文件'
  }
  if (
    file.type &&
    !file.type.toLowerCase().startsWith('image/') &&
    file.type.toLowerCase() !== 'application/octet-stream'
  ) {
    return '不支持的贴图文件类型，请上传 png / webp / jpg / jpeg / svg 图片'
  }
  return ''
}

/* -------------------------------------------------------------------------- */
/* 方案编辑器草稿模型                                                           */
/* -------------------------------------------------------------------------- */

export type RuleFieldKey =
  | 'match'
  | 'fillMode'
  | 'color'
  | 'textureId'
  | 'uvScale'
  | 'opacity'
  | 'roughness'

export type RuleErrors = Partial<Record<RuleFieldKey, string>>

export interface RuleDraft {
  /** 仅用于 v-for key 与错误映射，不提交到服务端。 */
  uid: number
  stratumCode: string
  lithologyCode: string
  keywordsText: string
  fillMode: GeologyFillMode
  color: string
  textureId: number | null
  uvScale: number | null
  opacity: number | null
  roughness: number | null
}

export const RULE_FIELD_ERROR_ORDER: RuleFieldKey[] = [
  'match',
  'fillMode',
  'color',
  'textureId',
  'uvScale',
  'opacity',
  'roughness',
]

/**
 * 规则预览所需的最小规则字段集合（方案列表 / 编辑器草稿预览共用）。
 * 完整 `GeologyRule` 天然满足该结构。
 */
export type PreviewableRule = Pick<
  GeologyRule,
  'stratumCode' | 'lithologyCode' | 'matchKeywords' | 'fillMode' | 'color' | 'textureId'
>

/**
 * Naive UI 的 `input-props` 在类型上仅接受 `InputHTMLAttributes`，不包含 `data-*` 键；
 * 运行时这些属性会被原样合并到内部 `<input>` / `<textarea>` 上。此辅助函数用于附加
 * `data-*` 测试钩子并保持 TS 严格模式通过。
 */
export function inputAttrs(
  attrs: Record<string, string | number | boolean | undefined>,
): InputHTMLAttributes {
  return attrs as InputHTMLAttributes
}

export function draftRuleToPreviewRule(
  rule: RuleDraft,
): PreviewableRule {
  return {
    stratumCode: rule.stratumCode.trim() || null,
    lithologyCode: rule.lithologyCode.trim() || null,
    matchKeywords: parseKeywords(rule.keywordsText),
    fillMode: rule.fillMode,
    color: rule.color,
    textureId: rule.textureId,
  }
}
