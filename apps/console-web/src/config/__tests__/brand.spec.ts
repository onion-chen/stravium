import { describe, expect, it } from 'vitest'
import {
  BRAND_ICON_SRC,
  BRAND_NAME,
  BRAND_SUBTITLE,
  formatDocumentTitle,
} from '@/config/brand'

describe('brand config', () => {
  it('exposes unified Stravium brand constants', () => {
    expect(BRAND_NAME).toBe('Stravium')
    expect(BRAND_SUBTITLE).toBe('空间数据控制台')
    expect(BRAND_ICON_SRC).toBe('/stravium-icon.svg')
  })

  it('formats document title with page title and Stravium suffix', () => {
    expect(formatDocumentTitle('工作台概览')).toBe('工作台概览 - Stravium')
    expect(formatDocumentTitle('  登录  ')).toBe('登录 - Stravium')
  })

  it('falls back to Stravium when page title is empty or missing', () => {
    expect(formatDocumentTitle('')).toBe('Stravium')
    expect(formatDocumentTitle('   ')).toBe('Stravium')
    expect(formatDocumentTitle(undefined)).toBe('Stravium')
    expect(formatDocumentTitle(null)).toBe('Stravium')
  })
})
