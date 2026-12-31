import { describe, expect, it } from 'vitest'
import {
  computeSphericalPolygonArea,
  createToolResultId,
  formatAngle,
  formatArea,
  formatDistance,
  formatElevation,
  formatLonLat,
  formatMinutesToTime,
  haversineDistance,
  isPointInPolygon,
} from '@/utils/mapTools/formatters'

describe('mapTools formatters', () => {
  it('generates unique result IDs with prefix', () => {
    const a = createToolResultId('dist')
    const b = createToolResultId('dist')
    expect(a.startsWith('dist-')).toBe(true)
    expect(a).not.toBe(b)
  })

  it('formats distance across units and invalid inputs', () => {
    expect(formatDistance(-1)).toBe('—')
    expect(formatDistance(Number.NaN)).toBe('—')
    expect(formatDistance(12.345)).toBe('12.35 m')
    expect(formatDistance(150.4)).toBe('150.4 m')
    expect(formatDistance(1500)).toBe('1.500 km')
    expect(formatDistance(12500)).toBe('12.50 km')
    expect(formatDistance(500, 'km')).toBe('0.500 km')
  })

  it('formats area across auto, m2, km2, mu, and ha', () => {
    expect(formatArea(-5)).toBe('—')
    expect(formatArea(250.56)).toBe('250.56 m²')
    expect(formatArea(2500.56)).toBe('2500.6 m²')
    expect(formatArea(2_000_000)).toBe('2.0000 km²')
    expect(formatArea(15_000_000)).toBe('15.00 km²')
    expect(formatArea(666.6666667, 'mu')).toBe('1.00 亩')
    expect(formatArea(20_000, 'ha')).toBe('2.000 公顷')
  })

  it('formats elevation, angle, and lon/lat with optional sign', () => {
    expect(formatElevation(Number.NaN)).toBe('—')
    expect(formatElevation(12.345, true)).toBe('+12.35 m')
    expect(formatElevation(-3.2, true)).toBe('-3.20 m')
    expect(formatAngle(45.67, true)).toBe('+45.7°')
    expect(formatAngle(-10.2, true)).toBe('-10.2°')
    expect(formatLonLat(116.397128, 39.916527)).toBe('116.397128°, 39.916527°')
    expect(formatLonLat(Number.POSITIVE_INFINITY, 0)).toBe('—')
  })

  it('clamps and formats minutes to HH:mm', () => {
    expect(formatMinutesToTime(-10)).toBe('00:00')
    expect(formatMinutesToTime(90)).toBe('01:30')
    expect(formatMinutesToTime(1500)).toBe('23:59')
  })
})

describe('mapTools geometry helpers', () => {
  it('computes haversine distance accurately', () => {
    expect(haversineDistance(116.4, 39.9, 116.4, 39.9)).toBe(0)
    // 北京 (116.4074, 39.9042) 到上海 (121.4737, 31.2304) 约 1068 km
    const meters = haversineDistance(116.4074, 39.9042, 121.4737, 31.2304)
    expect(meters).toBeGreaterThan(1_060_000)
    expect(meters).toBeLessThan(1_080_000)
  })

  it('computes spherical polygon area', () => {
    expect(computeSphericalPolygonArea([[0, 0], [1, 1]])).toBe(0)
    const sqMeters = computeSphericalPolygonArea([
      [0, 0],
      [1, 0],
      [1, 1],
      [0, 1],
    ])
    // 赤道附近 1°×1° 约 12,300 km²
    expect(sqMeters / 1_000_000).toBeGreaterThan(12_000)
    expect(sqMeters / 1_000_000).toBeLessThan(12_600)
  })

  it('checks point-in-polygon including concave shapes', () => {
    const uShape: Array<[number, number]> = [
      [0, 0],
      [10, 0],
      [10, 10],
      [7, 10],
      [7, 3],
      [3, 3],
      [3, 10],
      [0, 10],
    ]
    expect(isPointInPolygon(1, 5, uShape)).toBe(true)
    expect(isPointInPolygon(5, 1, uShape)).toBe(true)
    expect(isPointInPolygon(5, 6, uShape)).toBe(false)
    expect(isPointInPolygon(12, 5, uShape)).toBe(false)
  })
})
