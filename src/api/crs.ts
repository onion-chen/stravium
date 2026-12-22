import { http } from '@/utils/http'
import type { CrsOption } from '@/types/domain'

export interface CrsCatalogQuery {
  q?: string
  type?: 'geographic' | 'projected' | string
  group?: string
}

function normalizeCrsOption(raw: unknown): CrsOption | null {
  if (!raw || typeof raw !== 'object') return null
  const source = raw as Record<string, unknown>
  const srid = Number(source.srid)
  if (!Number.isFinite(srid)) return null
  const type = source.type === 'projected' ? 'projected' : 'geographic'
  const unit = source.unit === 'metre' ? 'metre' : 'degree'
  return {
    srid,
    code: typeof source.code === 'string' && source.code.trim() ? source.code.trim() : `EPSG:${srid}`,
    name: typeof source.name === 'string' ? source.name : `EPSG:${srid}`,
    englishName: typeof source.englishName === 'string' ? source.englishName : '',
    type,
    group: typeof source.group === 'string' ? source.group : '',
    groupLabel: typeof source.groupLabel === 'string' ? source.groupLabel : '其他坐标系',
    unit,
    zone: typeof source.zone === 'string' && source.zone.trim() ? source.zone : null,
    areaOfUse: typeof source.areaOfUse === 'string' ? source.areaOfUse : '',
    recommended: Boolean(source.recommended),
  }
}

/** GET /api/v1/admin/crs —— 标准坐标系目录（支持 q / type / group 过滤，无分页）。 */
export async function fetchCrsCatalog(params: CrsCatalogQuery = {}): Promise<CrsOption[]> {
  const query: Record<string, string> = {}
  if (params.q?.trim()) query.q = params.q.trim()
  if (params.type?.trim()) query.type = params.type.trim()
  if (params.group?.trim()) query.group = params.group.trim()
  const data = await http.get<unknown>('/api/v1/admin/crs', { params: query })
  if (!Array.isArray(data)) return []
  return data
    .map(normalizeCrsOption)
    .filter((item): item is CrsOption => item !== null)
}
