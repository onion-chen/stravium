import { describe, expect, it } from 'vitest'
import {
  formatMetaBbox,
  formatMetaCount,
  formatMetaRawNumber,
  parseGeologyMeta,
  parseGravityFieldMeta,
  parseMetaJson,
  parseModel3dMeta,
  parseThreeModelMeta,
} from '@/utils/datasetMeta'

describe('parseMetaJson', () => {
  it('parses valid object, JSON string, and double-encoded JSON string', () => {
    expect(parseMetaJson({ a: 1 })).toEqual({ a: 1 })
    expect(parseMetaJson('{"a": 2}')).toEqual({ a: 2 })
    expect(parseMetaJson(JSON.stringify('{"a": 3}'))).toEqual({ a: 3 })
  })

  it('returns null for empty, invalid JSON, primitives, and arrays', () => {
    expect(parseMetaJson('')).toBeNull()
    expect(parseMetaJson('   ')).toBeNull()
    expect(parseMetaJson('not-json')).toBeNull()
    expect(parseMetaJson('[1, 2, 3]')).toBeNull()
    expect(parseMetaJson(null)).toBeNull()
    expect(parseMetaJson(undefined)).toBeNull()
  })
})

describe('formatters', () => {
  it('formats 2D and 3D bboxes and handles null', () => {
    expect(formatMetaBbox(null)).toBe('—')
    expect(formatMetaBbox({ min: [0, 1], max: [2, 3], dimension: 2 })).toBe(
      'min (0, 1) → max (2, 3)',
    )
    expect(formatMetaBbox({ min: [0, 1, 2], max: [3, 4, 5], dimension: 3 })).toBe(
      'min (0, 1, 2) → max (3, 4, 5)',
    )
  })

  it('formats counts and raw numbers safely', () => {
    expect(formatMetaCount(null)).toBe('—')
    expect(formatMetaCount(12345)).toBe('12,345')
    expect(formatMetaRawNumber(null)).toBe('—')
    expect(formatMetaRawNumber(12.5)).toBe('12.5')
  })
})

describe('parseThreeModelMeta & parseModel3dMeta', () => {
  it('parses nested stats, aliases, flat vertex/triangle arrays, and animations', () => {
    const meta = parseThreeModelMeta({
      stats: {
        vertex_count: 1024,
        triangles: [0, 1, 2, 3, 4, 5],
        meshCount: 3,
        materials: 2,
        animations: [{ name: 'walk' }, 'idle'],
        bbox: [0, 0, 0, 10, 20, 30],
      },
    })
    expect(meta.hasAny).toBe(true)
    expect(meta.vertexCount).toBe(1024)
    expect(meta.triangleCount).toBe(2)
    expect(meta.meshCount).toBe(3)
    expect(meta.materialCount).toBe(2)
    expect(meta.animationCount).toBe(2)
    expect(meta.animationNames).toEqual(['walk', 'idle'])
    expect(meta.bbox?.dimension).toBe(3)
  })

  it('returns hasAny=false for empty object', () => {
    expect(parseThreeModelMeta({}).hasAny).toBe(false)
  })

  it('distinguishes tiles vs single_model vs empty/invalid in parseModel3dMeta', () => {
    expect(parseModel3dMeta('').kind).toBe('empty')
    expect(parseModel3dMeta('{bad').kind).toBe('invalid')
    expect(parseModel3dMeta({ vertexCount: 100, triangleCount: 50 }).kind).toBe('single_model')
    expect(
      parseModel3dMeta({ tilesetKey: 'models/1/tileset.json', tileCount: 12 }).kind,
    ).toBe('tiles')
  })
})

describe('parseGravityFieldMeta', () => {
  it('parses quantity, unit, grid object, Chinese boolean string, epochs, and range', () => {
    const meta = parseGravityFieldMeta({
      quantity: 'gravity_anomaly',
      unit: 'mGal',
      grid: { nx: 360, ny: 180 },
      time_varying: '是',
      epochs: ['2025-01', '2025-06', '2025-12'],
    })
    expect(meta.hasAny).toBe(true)
    expect(meta.quantity).toBe('gravity_anomaly')
    expect(meta.unit).toBe('mGal')
    expect(meta.gridWidth).toBe(360)
    expect(meta.gridHeight).toBe(180)
    expect(meta.gridText).toBe('360 × 180')
    expect(meta.timeVarying).toBe(true)
    expect(meta.timeVaryingText).toBe('是（时变）')
    expect(meta.epochCount).toBe(3)
    expect(meta.timeRangeText).toBe('2025-01 → 2025-12')
  })

  it('handles static string and numeric boolean flags', () => {
    const meta = parseGravityFieldMeta({ timeVarying: 'static' })
    expect(meta.timeVarying).toBe(false)
    expect(meta.timeVaryingText).toBe('否（静态）')
    expect(meta.timeRangeText).toBe('静态（非时变）')
  })
})

describe('parseGeologyMeta', () => {
  it('parses boreholeCount, strataCount, interpolation, gridSize, warnings, and elevationRange', () => {
    const meta = parseGeologyMeta({
      kind: 'geology_model',
      boreholeCount: 12,
      stratumCount: 5,
      interpolation: 'KRIGING',
      gridSize: 100,
      bufferRatio: 0.1,
      warnings: ['孔 BH-03 存在缺芯'],
      elevationRange: { min: -120.5, max: 45.2 },
    })
    expect(meta.hasAny).toBe(true)
    expect(meta.boreholeCount).toBe(12)
    expect(meta.strataCount).toBe(5)
    expect(meta.interpolation).toBe('kriging')
    expect(meta.gridSize).toBe(100)
    expect(meta.gridText).toBe('100 × 100')
    expect(meta.warnings).toEqual(['孔 BH-03 存在缺芯'])
    expect(meta.elevationRangeText).toContain('-120.5')
  })

  it('returns hasAny=false for empty or invalid JSON', () => {
    expect(parseGeologyMeta(null).hasAny).toBe(false)
    expect(parseGeologyMeta('{bad').hasAny).toBe(false)
  })
})
