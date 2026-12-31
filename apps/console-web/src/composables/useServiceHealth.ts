import { computed, ref } from 'vue'
import { ping } from '@/api/auth'
import type { PingStatusView, ServiceHealthStatus, ServiceKey } from '@/types/api'

export type AggregateHealth = 'checking' | 'healthy' | 'degraded' | 'offline'
export type ServiceState = 'checking' | 'online' | 'offline'

export interface ServiceMeta {
  key: ServiceKey
  label: string
  role: string
  endpoint: string
}

export interface ServiceHealthItem extends ServiceMeta {
  state: ServiceState
  online: boolean
  status: 'up' | 'down' | 'unknown'
  latencyMs: number | null
  latencyLabel: string
  error: string | null
}

/** 三服务元信息：API（控制面）/ GDAL（计算面）/ Mapnik（出图面） */
export const SERVICE_HEALTH_META: readonly ServiceMeta[] = [
  { key: 'console', label: 'API', role: '控制面', endpoint: '127.0.0.1:8081 /api/v1/ping' },
  { key: 'gdal', label: 'GDAL', role: '计算面', endpoint: '127.0.0.1:9090 /readyz' },
  { key: 'mapnik', label: 'Mapnik', role: '出图面', endpoint: '127.0.0.1:8082 /readyz' },
]

function offlineStatus(error: string | null): ServiceHealthStatus {
  return { online: false, status: 'down', latencyMs: 0, error }
}

function normalizeServiceStatus(raw: unknown, fallbackError: string): ServiceHealthStatus {
  if (!raw || typeof raw !== 'object') return offlineStatus(fallbackError)
  const value = raw as Record<string, unknown>
  const online = typeof value.online === 'boolean' ? value.online : value.status === 'up'
  const rawLatency = Number(value.latencyMs)
  const latencyMs = Number.isFinite(rawLatency) && rawLatency >= 0 ? Math.round(rawLatency) : 0
  const error =
    typeof value.error === 'string' && value.error.trim().length > 0 ? value.error.trim() : null
  if (online) return { online: true, status: 'up', latencyMs, error: null }
  return { online: false, status: 'down', latencyMs, error: error ?? fallbackError }
}

/**
 * 规范化 GET /api/v1/ping：
 * 新契约 { pong, services: { console, gdal, mapnik } }；
 * 兼容旧版仅返回 { pong: true } 的探针（控制面在线，但未上报计算/出图面状态）。
 */
export function normalizePingStatus(raw: unknown): PingStatusView {
  const value = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {}
  const services =
    value.services && typeof value.services === 'object'
      ? (value.services as Record<string, unknown>)
      : null

  if (!services) {
    const reachable = value.pong === true
    return {
      pong: true,
      services: {
        console: reachable
          ? { online: true, status: 'up', latencyMs: 0, error: null }
          : offlineStatus('探针未返回有效响应'),
        gdal: offlineStatus('旧版探针未上报 GDAL 服务状态'),
        mapnik: offlineStatus('旧版探针未上报 Mapnik 服务状态'),
      },
    }
  }

  return {
    pong: true,
    services: {
      console: normalizeServiceStatus(services.console, '控制面状态未上报'),
      gdal: normalizeServiceStatus(services.gdal, 'GDAL 计算面状态未上报'),
      mapnik: normalizeServiceStatus(services.mapnik, 'Mapnik 出图面状态未上报'),
    },
  }
}

const health = ref<PingStatusView | null>(null)
const probing = ref(false)
const probeError = ref<string | null>(null)
const lastCheckedAt = ref<number | null>(null)
let inflight: Promise<PingStatusView | null> | null = null

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message
  return '请求 /api/v1/ping 失败'
}

/**
 * 重新探测三服务连通性；并发点击/多组件同时触发时复用同一个在途请求。
 * 不抛出异常：请求失败时降级为全部离线，并写入 console.error。
 */
function refreshServiceHealth(): Promise<PingStatusView | null> {
  if (inflight) return inflight
  probing.value = true
  probeError.value = null

  const run = async (): Promise<PingStatusView | null> => {
    try {
      const result = normalizePingStatus(await ping())
      health.value = result
      return result
    } catch (err) {
      const reason = errorMessage(err)
      probeError.value = reason
      const failed: PingStatusView = {
        pong: true,
        services: {
          console: offlineStatus(reason),
          gdal: offlineStatus('控制面探针请求失败，未能探测 GDAL'),
          mapnik: offlineStatus('控制面探针请求失败，未能探测 Mapnik'),
        },
      }
      health.value = failed
      return failed
    } finally {
      probing.value = false
      lastCheckedAt.value = Date.now()
      inflight = null
    }
  }

  const task = run()
  inflight = task
  return task
}

const services = computed<ServiceHealthItem[]>(() =>
  SERVICE_HEALTH_META.map((meta) => {
    const status = health.value?.services[meta.key] ?? null
    const state: ServiceState = !status ? 'checking' : status.online ? 'online' : 'offline'
    const latencyMs = status ? status.latencyMs : null
    return {
      ...meta,
      state,
      online: state === 'online',
      status: state === 'online' ? 'up' : state === 'offline' ? 'down' : 'unknown',
      latencyMs,
      latencyLabel: latencyMs === null ? '—' : `${latencyMs} ms`,
      error: state === 'offline' ? (status?.error ?? '服务离线') : null,
    }
  }),
)

const aggregateHealth = computed<AggregateHealth>(() => {
  const current = health.value
  if (!current) return 'checking'
  const { console: consoleSvc, gdal, mapnik } = current.services
  if (!consoleSvc.online) return 'offline'
  if (gdal.online && mapnik.online) return 'healthy'
  return 'degraded'
})

const onlineCount = computed(() => services.value.filter((item) => item.online).length)

const badgeText = computed(() => {
  switch (aggregateHealth.value) {
    case 'healthy':
      return `服务正常 / ${onlineCount.value}/3 ONLINE`
    case 'degraded':
      return `部分离线 / ${onlineCount.value}/3 ONLINE`
    case 'offline':
      return 'API OFFLINE'
    default:
      return '探测中…'
  }
})

const lastCheckedLabel = computed(() =>
  lastCheckedAt.value
    ? new Date(lastCheckedAt.value).toLocaleTimeString('zh-CN', {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
    : '尚未探测',
)

export function serviceStateLabel(state: ServiceState): string {
  if (state === 'online') return '在线'
  if (state === 'offline') return '离线'
  return '探测中…'
}

/**
 * 三服务连通性状态（模块级共享）：顶栏徽章与工作台概览卡片读取同一份探针结果。
 * 顶栏/工作台任一入口点击刷新后，两侧同步更新。
 */
export function useServiceHealth() {
  return {
    health,
    probeError,
    probing,
    lastCheckedAt,
    lastCheckedLabel,
    services,
    aggregateHealth,
    onlineCount,
    badgeText,
    refreshServiceHealth,
  }
}
