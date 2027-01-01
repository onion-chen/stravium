export const BRAND_NAME = 'Stravium'
export const BRAND_SUBTITLE = '空间数据控制台'
export const BRAND_ICON_SRC = '/stravium-icon.svg'

export function formatDocumentTitle(pageTitle?: unknown): string {
  const normalized = typeof pageTitle === 'string' ? pageTitle.trim() : ''
  return normalized ? `${normalized} - ${BRAND_NAME}` : BRAND_NAME
}
