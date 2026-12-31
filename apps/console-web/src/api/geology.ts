import { http } from '@/utils/http'
import type { PageResult } from '@/types/api'
import type {
  GeologyScheme,
  GeologySchemePayload,
  GeologyTemplateFormat,
  GeologyTexture,
  GeologyTextureCreatePayload,
  GeologyTextureUpdatePayload,
  GeologyValidateResult,
} from '@/types/geology'
import {
  normalizeGeologyScheme,
  normalizeGeologyTexture,
  normalizeGeologyValidateResult,
} from '@/utils/geology'

export interface GeologyTextureListQuery {
  page?: number
  size?: number
  lithologyCode?: string
  textureType?: string
  q?: string
}

function normalizeTexturePage(raw: unknown): PageResult<GeologyTexture> {
  if (Array.isArray(raw)) {
    const list = raw.map(normalizeGeologyTexture)
    return { list, total: list.length, page: 1, size: list.length || 10 }
  }
  if (raw && typeof raw === 'object') {
    const source = raw as Record<string, unknown>
    const rawList = Array.isArray(source.list)
      ? source.list
      : Array.isArray(source.records)
        ? source.records
        : Array.isArray(source.items)
          ? source.items
          : []
    const list = rawList.map(normalizeGeologyTexture)
    const total = Number.isFinite(Number(source.total)) ? Number(source.total) : list.length
    const page = Number.isFinite(Number(source.page)) ? Number(source.page) : 1
    const size = Number.isFinite(Number(source.size)) ? Number(source.size) : list.length || 50
    return { list, total, page, size }
  }
  return { list: [], total: 0, page: 1, size: 50 }
}

/** GET /api/v1/admin/geology/textures（分页；兼容数组 / PageResult 两种响应）。 */
export async function listGeologyTextures(
  params: GeologyTextureListQuery = {},
): Promise<PageResult<GeologyTexture>> {
  const data = await http.get<unknown>('/api/v1/admin/geology/textures', {
    params: { page: 1, size: 100, ...params },
  })
  return normalizeTexturePage(data)
}

/** 拉取全部贴图（最多 100 条，后端上限）。 */
export async function listAllGeologyTextures(): Promise<GeologyTexture[]> {
  const result = await listGeologyTextures({ page: 1, size: 100 })
  return result.list
}

export function buildGeologyTextureFormData(payload: GeologyTextureCreatePayload): FormData {
  const form = new FormData()
  form.append('code', payload.code.trim())
  form.append('name', payload.name.trim())
  form.append('lithologyCode', payload.lithologyCode.trim())
  form.append('textureType', payload.textureType)
  if (payload.defaultUvScale !== undefined && Number.isFinite(payload.defaultUvScale)) {
    form.append('defaultUvScale', String(payload.defaultUvScale))
  }
  if (payload.svgPattern && payload.svgPattern.trim()) {
    form.append('svgPattern', payload.svgPattern.trim())
  }
  if (payload.file) form.append('file', payload.file)
  return form
}

/** POST /api/v1/admin/geology/textures（multipart，至少 file 或 svgPattern 之一）。 */
export async function createGeologyTexture(
  payload: GeologyTextureCreatePayload | FormData,
): Promise<GeologyTexture> {
  const form = payload instanceof FormData ? payload : buildGeologyTextureFormData(payload)
  const data = await http.post<unknown>('/api/v1/admin/geology/textures', form)
  return normalizeGeologyTexture(data)
}

/** PUT /api/v1/admin/geology/textures/{id}（JSON 更新元数据，或 multipart 同时替换文件）。 */
export async function updateGeologyTexture(
  id: number,
  payload: GeologyTextureUpdatePayload | FormData,
): Promise<GeologyTexture> {
  const data = await http.put<unknown>(`/api/v1/admin/geology/textures/${id}`, payload)
  return normalizeGeologyTexture(data)
}

export function deleteGeologyTexture(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/geology/textures/${id}`)
}

/** GET /api/v1/admin/geology/schemes（返回数组，非分页）。 */
export async function listGeologySchemes(): Promise<GeologyScheme[]> {
  const data = await http.get<unknown>('/api/v1/admin/geology/schemes')
  const rawList = Array.isArray(data)
    ? data
    : data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>).list)
      ? ((data as Record<string, unknown>).list as unknown[])
      : []
  return rawList.map(normalizeGeologyScheme)
}

export async function getGeologyScheme(id: number): Promise<GeologyScheme> {
  const data = await http.get<unknown>(`/api/v1/admin/geology/schemes/${id}`)
  return normalizeGeologyScheme(data)
}

export async function createGeologyScheme(payload: GeologySchemePayload): Promise<GeologyScheme> {
  const data = await http.post<unknown>('/api/v1/admin/geology/schemes', payload)
  return normalizeGeologyScheme(data)
}

export async function updateGeologyScheme(
  id: number,
  payload: GeologySchemePayload,
): Promise<GeologyScheme> {
  const data = await http.put<unknown>(`/api/v1/admin/geology/schemes/${id}`, payload)
  return normalizeGeologyScheme(data)
}

/** POST /api/v1/admin/geology/schemes/{id}/clone（支持内置方案复制派生）。 */
export async function cloneGeologyScheme(id: number, name?: string): Promise<GeologyScheme> {
  const data = await http.post<unknown>(
    `/api/v1/admin/geology/schemes/${id}/clone`,
    name && name.trim() ? { name: name.trim() } : {},
  )
  return normalizeGeologyScheme(data)
}

/** PUT /api/v1/admin/geology/schemes/{id}/default（设为租户默认方案）。 */
export async function setDefaultGeologyScheme(id: number): Promise<GeologyScheme> {
  const data = await http.put<unknown>(`/api/v1/admin/geology/schemes/${id}/default`)
  return normalizeGeologyScheme(data)
}

export function deleteGeologyScheme(id: number): Promise<void> {
  return http.delete<void>(`/api/v1/admin/geology/schemes/${id}`)
}

/* -------------------------------------------------------------------------- */
/* 钻孔模板与质检                                                               */
/* -------------------------------------------------------------------------- */

const TEMPLATE_FILENAMES: Record<GeologyTemplateFormat, string> = {
  zip: 'borehole-template.zip',
  xlsx: 'borehole-template.xlsx',
  csv: 'borehole-template.csv',
}

/** GET /api/v1/admin/geology/templates/{format}（原始二进制响应，非 ApiResponse）。 */
export async function fetchGeologyTemplate(format: GeologyTemplateFormat): Promise<Blob> {
  return http.get<Blob>(`/api/v1/admin/geology/templates/${format}`, {
    responseType: 'blob',
    timeout: 60000,
  })
}

/** 下载标准钻孔模板并触发浏览器保存。 */
export async function downloadGeologyTemplate(format: GeologyTemplateFormat): Promise<void> {
  const blob = await fetchGeologyTemplate(format)
  const url = URL.createObjectURL(blob)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = TEMPLATE_FILENAMES[format]
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

/** POST /api/v1/admin/geology/validate（multipart：上传钻孔文件，显式 srid）。 */
export async function validateGeologyFile(
  file: File,
  srid: number,
): Promise<GeologyValidateResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('srid', String(srid))
  const data = await http.post<unknown>('/api/v1/admin/geology/validate', form)
  return normalizeGeologyValidateResult(data)
}

/** POST /api/v1/admin/geology/validate（JSON：校验已上传的 geology 数据集）。 */
export async function validateGeologyDataset(
  datasetId: number,
  srid: number,
): Promise<GeologyValidateResult> {
  const data = await http.post<unknown>('/api/v1/admin/geology/validate', {
    datasetId,
    srid,
  })
  return normalizeGeologyValidateResult(data)
}

/** 通用质检入口：传入 FormData / File 时走 multipart，否则按 datasetId 走 JSON。 */
export async function validateGeology(
  input:
    | { file: File; srid: number }
    | { datasetId: number; srid: number }
    | FormData,
): Promise<GeologyValidateResult> {
  if (input instanceof FormData) {
    const data = await http.post<unknown>('/api/v1/admin/geology/validate', input)
    return normalizeGeologyValidateResult(data)
  }
  if ('file' in input) return validateGeologyFile(input.file, input.srid)
  return validateGeologyDataset(input.datasetId, input.srid)
}
