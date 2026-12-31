import { describe, expect, it } from 'vitest'
import {
  createDefaultStyleConfig,
  formatLabelTemplate,
  hasGisStylePayload,
  matchRuleBasedSymbol,
  resolveGisStyleConfig,
  toGisStylePayload,
  validateGisStyle,
} from '@/utils/gisStyle'

describe('V13 gisStyle resolve / serialize round-trip', () => {
  it('recognizes ruleBased payload as valid style data', () => {
    expect(hasGisStylePayload({ ruleBased: { rules: [] } })).toBe(true)
  })

  it('round-trips point rotation, polygon fillPattern, label template & typography, ruleBased, and raster colorizer', () => {
    const resolved = resolveGisStyleConfig({
      renderMode: 'rule_based',
      point: {
        shape: 'triangle',
        size: 14,
        fillColor: '#ef4444',
        rotation: 45,
        rotationField: 'azimuth',
      },
      polygon: {
        fillColor: '#3b82f6',
        fillPattern: 'crosshatch',
        patternColor: '#1e3a8a',
        patternSpacing: 12,
        patternStrokeWidth: 1.5,
      },
      label: {
        enabled: true,
        field: 'name',
        template: '{name} ({code})',
        wrapWidth: 120,
        characterSpacing: 2,
        repeatDistance: 250,
        rotation: -15,
      },
      ruleBased: {
        rules: [
          {
            name: '高速公路',
            enabled: true,
            filterField: 'road_class',
            filterOperator: 'in',
            filterValue: ['motorway', 'trunk'],
            minZoom: 6,
            maxZoom: 18,
            symbol: {
              strokeColor: '#dc2626',
              strokeWidth: 4,
              rotation: 10,
              fillPattern: 'hatch_45',
              patternColor: '#991b1b',
            },
          },
        ],
        showOther: true,
        otherLabel: '其他道路',
        otherSymbol: { strokeColor: '#64748b' },
      },
      raster: {
        opacity: 0.85,
        scaling: 'near',
        colorizer: {
          mode: 'discrete',
          defaultColor: '#000000',
          defaultOpacity: 0,
          stops: [
            { value: 0, color: '#2563eb', opacity: 1, label: '低值' },
            { value: 100, color: '#ef4444', opacity: 0.9, label: '高值' },
          ],
        },
      },
    })

    expect(resolved.renderMode).toBe('rule_based')
    expect(resolved.point.rotation).toBe(45)
    expect(resolved.point.rotationField).toBe('azimuth')
    expect(resolved.polygon.fillPattern).toBe('crosshatch')
    expect(resolved.polygon.patternColor).toBe('#1E3A8A')
    expect(resolved.polygon.patternSpacing).toBe(12)
    expect(resolved.polygon.patternStrokeWidth).toBe(1.5)
    expect(resolved.label.template).toBe('{name} ({code})')
    expect(resolved.label.wrapWidth).toBe(120)
    expect(resolved.label.characterSpacing).toBe(2)
    expect(resolved.label.repeatDistance).toBe(250)
    expect(resolved.label.rotation).toBe(-15)
    expect(resolved.ruleBased.rules).toHaveLength(1)
    expect(resolved.ruleBased.rules[0].filterValue).toEqual(['motorway', 'trunk'])
    expect(resolved.raster.colorizer?.mode).toBe('discrete')
    expect(resolved.raster.colorizer?.stops).toHaveLength(2)

    const payload = toGisStylePayload(resolved)
    // Legacy top-level 6 fields are preserved
    expect(payload.fillColor).toBe('#3B82F6')
    expect(payload.strokeColor).toBe('#1D4ED8')
    expect(payload.renderMode).toBe('rule_based')
    expect(payload.point?.rotation).toBe(45)
    expect(payload.point?.rotationField).toBe('azimuth')
    expect(payload.polygon?.fillPattern).toBe('crosshatch')
    expect(payload.label?.template).toBe('{name} ({code})')
    expect(payload.ruleBased?.rules).toHaveLength(1)
    expect(payload.ruleBased?.rules[0].symbol?.fillPattern).toBe('hatch_45')
    expect(payload.raster?.colorizer?.stops).toHaveLength(2)
  })

  it('omits raster.colorizer in payload when disabled', () => {
    const style = createDefaultStyleConfig()
    style.raster.colorizer = null
    const payload = toGisStylePayload(style)
    expect(payload.raster?.colorizer).toBeUndefined()
  })
})

describe('V13 validateGisStyle', () => {
  it('requires at least one enabled rule in rule_based mode', () => {
    const style = createDefaultStyleConfig()
    style.renderMode = 'rule_based'
    expect(validateGisStyle(style, false)).toContain('规则')
  })

  it('validates rule filterField, in operator array, and zoom range', () => {
    const style = createDefaultStyleConfig()
    style.renderMode = 'rule_based'
    style.ruleBased.rules = [
      {
        name: '规则1',
        enabled: true,
        filterField: '1invalid',
        filterOperator: 'eq',
        filterValue: 'a',
        minZoom: null,
        maxZoom: null,
        symbol: { fillColor: '#3B82F6' },
      },
    ]
    expect(validateGisStyle(style, false)).toContain('字段名')

    style.ruleBased.rules[0].filterField = 'road_class'
    style.ruleBased.rules[0].filterOperator = 'in'
    style.ruleBased.rules[0].filterValue = []
    expect(validateGisStyle(style, false)).toContain('包含于')

    style.ruleBased.rules[0].filterValue = ['primary']
    style.ruleBased.rules[0].minZoom = 12
    style.ruleBased.rules[0].maxZoom = 8
    expect(validateGisStyle(style, false)).toContain('缩放层级')

    style.ruleBased.rules[0].minZoom = 6
    style.ruleBased.rules[0].maxZoom = 14
    expect(validateGisStyle(style, false)).toBeNull()
  })

  it('allows label template without single field, and validates template placeholders', () => {
    const style = createDefaultStyleConfig()
    style.label.enabled = true
    style.label.field = ''
    style.label.template = ''
    expect(validateGisStyle(style, false)).toContain('标注')

    style.label.template = '{name} - {bad field}'
    expect(validateGisStyle(style, false)).toContain('模板')

    style.label.template = '{name} ({code})'
    expect(validateGisStyle(style, false)).toBeNull()
  })

  it('validates raster colorizer stop count, strict increasing values, and hex colors', () => {
    const style = createDefaultStyleConfig()
    style.raster.colorizer = {
      mode: 'linear',
      defaultColor: '#000000',
      defaultOpacity: 0,
      stops: [{ value: 10, color: '#2563EB', opacity: 1, label: '低' }],
    }
    expect(validateGisStyle(style, true)).toContain('2')

    style.raster.colorizer.stops = [
      { value: 10, color: '#2563EB', opacity: 1, label: '低' },
      { value: 10, color: '#EF4444', opacity: 1, label: '高' },
    ]
    expect(validateGisStyle(style, true)).toContain('递增')

    style.raster.colorizer.stops[1].value = 20
    style.raster.colorizer.stops[1].color = 'red'
    expect(validateGisStyle(style, true)).toContain('颜色')

    style.raster.colorizer.stops[1].color = '#EF4444'
    expect(validateGisStyle(style, true)).toBeNull()
  })
})

describe('V13 rule matching & label template formatting', () => {
  it('matches first enabled rule respecting operator and zoom range, falling back to otherSymbol', () => {
    const rules = {
      rules: [
        {
          name: '禁用规则',
          enabled: false,
          filterField: 'level',
          filterOperator: 'eq' as const,
          filterValue: 1,
          minZoom: null,
          maxZoom: null,
          symbol: { fillColor: '#000000' },
        },
        {
          name: '高优先级缩放过滤',
          enabled: true,
          filterField: 'level',
          filterOperator: 'gte' as const,
          filterValue: 2,
          minZoom: 10,
          maxZoom: 18,
          symbol: { fillColor: '#EF4444' },
        },
        {
          name: '包含于',
          enabled: true,
          filterField: 'kind',
          filterOperator: 'in' as const,
          filterValue: ['park', 'forest'],
          minZoom: null,
          maxZoom: null,
          symbol: { fillColor: '#10B981' },
        },
      ],
      showOther: true,
      otherLabel: '其他',
      otherSymbol: { fillColor: '#94A3B8' },
    }
    const getVal = (f: string) => ({ level: 3, kind: 'park' })[f]
    expect(matchRuleBasedSymbol(getVal, 12, rules)?.fillColor).toBe('#EF4444')
    expect(matchRuleBasedSymbol(getVal, 6, rules)?.fillColor).toBe('#10B981')
    expect(matchRuleBasedSymbol(() => 'other', 6, rules)?.fillColor).toBe('#94A3B8')
    expect(matchRuleBasedSymbol(() => 'other', 6, { ...rules, showOther: false })).toBeUndefined()
  })

  it('formats label template by replacing {field} placeholders', () => {
    const out = formatLabelTemplate('{name} ({code}) - {missing}', (field) => {
      const row: Record<string, unknown> = { name: '长江', code: 'R01' }
      return row[field]
    })
    expect(out).toBe('长江 (R01) - ')
  })
})
