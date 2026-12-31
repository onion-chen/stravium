export interface ApiResponse<T> {
  code: number
  message: string
  data: T
  traceId?: string
}

export interface PageQuery {
  page?: number
  size?: number
}

export interface PageResult<T> {
  list: T[]
  total: number
  page: number
  size: number
}

/** 单个服务的健康探针结果（由 GET /api/v1/ping 聚合返回） */
export interface ServiceHealthStatus {
  online: boolean
  status: 'up' | 'down'
  latencyMs: number
  error: string | null
}

export type ServiceKey = 'console' | 'gdal' | 'mapnik'

export interface PingServices {
  /** 控制面 gis-console-server（8081） */
  console: ServiceHealthStatus
  /** 计算面 gis-processor（9090/readyz） */
  gdal: ServiceHealthStatus
  /** 出图面 gis-map-server（8082/readyz） */
  mapnik: ServiceHealthStatus
}

/** GET /api/v1/ping 响应 data；兼容旧版 pong: true，新版本附带三服务聚合状态 */
export interface PingStatusView {
  pong: true
  services: PingServices
}

export class ApiError extends Error {
  code: number
  httpStatus?: number
  traceId?: string

  constructor(message: string, code: number, httpStatus?: number, traceId?: string) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.httpStatus = httpStatus
    this.traceId = traceId
  }
}
