import { getStoredToken, hasValidStoredToken } from './authStorage'

/**
 * 图层资源鉴权工具。
 *
 * 私有图层的瓦片、要素、地形、3D Tiles、模型等资源都需要携带当前登录用户的
 * Bearer 令牌。这里统一从本地登录态读取令牌并附加到请求头，避免各个工作台
 * 各自拼接。注意：外部底图（如 OSM）以及 data:/blob: 地址不应使用本工具。
 */

/**
 * 读取当前图层请求可用的 Bearer 令牌。
 * 仅当本地存在未过期的登录令牌时返回，否则返回 null。
 */
export function getLayerAuthToken(): string | null {
  if (!hasValidStoredToken()) return null
  const token = getStoredToken()
  return token ? token : null
}

/**
 * 生成普通对象形式的鉴权请求头：复制调用方传入的请求头，
 * 并在没有显式 Authorization 时补充 `Authorization: Bearer <token>`。
 */
export function getLayerAuthHeaderRecord(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) }
  const hasAuthorization = Object.keys(headers).some((key) => key.toLowerCase() === 'authorization')
  const token = getLayerAuthToken()
  if (token && !hasAuthorization) {
    headers.Authorization = `Bearer ${token}`
  }
  return headers
}

/**
 * 生成 Headers 形式的鉴权请求头：合并调用方传入的请求头，
 * 不会覆盖调用方显式设置的 Authorization。
 */
export function getLayerAuthHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra)
  const token = getLayerAuthToken()
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return headers
}

/**
 * 带登录态抓取图层资源。会自动附带 Bearer 令牌，并保留调用方原有的
 * 请求头（含显式 Authorization）、signal、cache 等配置。
 * data:/blob: 这类本地数据地址不附带鉴权头，直接按原样请求。
 */
export function layerFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  let url = ''
  if (typeof input === 'string') {
    url = input
  } else if (typeof URL !== 'undefined' && input instanceof URL) {
    url = input.href
  } else if (input && typeof input === 'object' && 'url' in input) {
    url = String((input as Request).url ?? '')
  }
  if (/^(data|blob):/i.test(url)) {
    return fetch(input, init)
  }

  // Request 对象自带的请求头不能丢，先合并它，再叠加 init.headers。
  const headers = new Headers(input instanceof Request ? input.headers : undefined)
  getLayerAuthHeaders().forEach((value, key) => headers.set(key, value))
  getLayerAuthHeaders(init?.headers).forEach((value, key) => headers.set(key, value))
  return fetch(input, { ...init, headers })
}
