import axios, { type AxiosError, type AxiosRequestConfig, isCancel } from 'axios'
import { ApiError, type ApiResponse } from '@/types/api'
import { generateTraceId } from './trace'
import { clearStoredAuth, getStoredToken, hasValidStoredToken } from './authStorage'
import { message } from './discrete'

declare module 'axios' {
  interface AxiosRequestConfig {
    silentError?: boolean
    skipAuth?: boolean
  }
}

const baseURL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')

const instance = axios.create({
  baseURL,
  timeout: 30000,
})

let redirectHandler: ((currentPath: string) => void) | null = null

export function registerUnauthorizedHandler(handler: (currentPath: string) => void): void {
  redirectHandler = handler
}

const ERROR_DEDUP_WINDOW_MS = 4500
const UNAUTHORIZED_REDIRECT_COOLDOWN_MS = 2000

const recentErrorShownAt = new Map<string, number>()
let lastUnauthorizedRedirectAt = 0

function showErrorMessage(text: string, traceId?: string): void {
  const now = Date.now()
  for (const [key, shownAt] of recentErrorShownAt) {
    if (now - shownAt >= ERROR_DEDUP_WINDOW_MS) {
      recentErrorShownAt.delete(key)
    }
  }
  const normalizedKey = text.trim()
  const prevShownAt = recentErrorShownAt.get(normalizedKey)
  if (prevShownAt !== undefined && now - prevShownAt < ERROR_DEDUP_WINDOW_MS) {
    return
  }
  recentErrorShownAt.set(normalizedKey, now)

  const content = traceId ? `${text}（排查编号：${traceId}）` : text
  message.error(content, { duration: ERROR_DEDUP_WINDOW_MS, closable: true })
}

function handleBusinessError(
  code: number,
  backendMessage: string | undefined,
  traceId: string | undefined,
  httpStatus: number | undefined,
  silentError?: boolean,
): ApiError {
  const isLoginPage = window.location.pathname === '/login'
  let displayMsg = backendMessage || '请求失败'

  switch (code) {
    case 40001:
      displayMsg = backendMessage || '提交的内容不正确，请检查后重试'
      break
    case 40101:
      if (isLoginPage) {
        displayMsg = '用户名或口令错误'
      } else {
        displayMsg = '登录已过期，请重新登录'
        const now = Date.now()
        if (now - lastUnauthorizedRedirectAt >= UNAUTHORIZED_REDIRECT_COOLDOWN_MS) {
          lastUnauthorizedRedirectAt = now
          clearStoredAuth()
          if (redirectHandler) {
            redirectHandler(window.location.pathname + window.location.search)
          } else {
            window.location.href = '/login'
          }
        }
      }
      break
    case 40301:
      displayMsg = backendMessage || '没有访问权限，请联系管理员'
      break
    case 40401:
      displayMsg = backendMessage || '请求的内容不存在或已被删除'
      break
    case 40901:
      displayMsg = backendMessage || '唯一标识冲突，请更换后重试'
      break
    case 41301:
      displayMsg = backendMessage || '上传文件超过 100MB 上限'
      break
    case 41501:
      displayMsg = backendMessage || '文件格式不支持，请更换文件后重试'
      break
    case 42901:
      displayMsg = backendMessage || '登录失败次数超限，请稍后再试'
      break
    case 50000:
    default:
      displayMsg = backendMessage || '服务异常，请稍后重试'
      break
  }

  const err = new ApiError(displayMsg, code, httpStatus, traceId)
  if (!silentError) {
    if (code === 50000 || code >= 50000 || (code !== 40101 && !backendMessage)) {
      showErrorMessage(displayMsg, traceId)
    } else if (code === 40001 || code === 40901 || code === 40301 || code === 40401 || code === 41301 || code === 41501 || code === 42901 || code === 40101) {
      showErrorMessage(displayMsg)
    } else {
      showErrorMessage(displayMsg, traceId)
    }
  }
  return err
}

/**
 * 读取错误响应中的业务信封：
 * - 普通 JSON：直接判断是否含数字 code；
 * - `responseType: 'blob'` 的下载失败：先读 Blob 文本再按 JSON 解析，保留后端中文 message。
 * 解析失败返回 null，由调用方按 HTTP 状态给出中文默认文案。
 */
async function extractErrorEnvelope(data: unknown): Promise<ApiResponse<unknown> | null> {
  let candidate: unknown = data
  if (typeof Blob !== 'undefined' && data instanceof Blob) {
    try {
      const text = await data.text()
      candidate = text ? JSON.parse(text) : null
    } catch {
      return null
    }
  }
  if (
    candidate &&
    typeof candidate === 'object' &&
    'code' in candidate &&
    typeof (candidate as { code?: unknown }).code === 'number'
  ) {
    return candidate as ApiResponse<unknown>
  }
  return null
}

instance.interceptors.request.use((config) => {
  config.headers = config.headers || {}
  if (!config.headers['X-Trace-Id']) {
    config.headers['X-Trace-Id'] = generateTraceId()
  }
  if (!config.skipAuth && hasValidStoredToken()) {
    const token = getStoredToken()
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
  }
  return config
})

instance.interceptors.response.use(
  (response) => {
    const payload = response.data as ApiResponse<unknown> | undefined
    if (payload && typeof payload === 'object' && 'code' in payload) {
      if (payload.code === 0) {
        return payload.data as never
      }
      const err = handleBusinessError(
        payload.code,
        payload.message,
        payload.traceId,
        response.status,
        response.config.silentError,
      )
      return Promise.reject(err)
    }
    return response.data as never
  },
  async (error: AxiosError<ApiResponse<unknown> | Blob>) => {
    // 请求被取消（切换页面 / 主动 abort）属于正常控制流，不弹红色错误提示
    if (isCancel(error) || error.code === 'ERR_CANCELED') {
      return Promise.reject(new ApiError('请求已取消', 0))
    }
    const silentError = error.config?.silentError
    const httpStatus = error.response?.status
    const payload = await extractErrorEnvelope(error.response?.data)

    if (payload) {
      const err = handleBusinessError(
        payload.code,
        payload.message,
        payload.traceId,
        httpStatus,
        silentError,
      )
      return Promise.reject(err)
    }

    // HTTP status fallback when response envelope is missing
    if (httpStatus) {
      const fallbackCode =
        httpStatus === 400
          ? 40001
          : httpStatus === 401
            ? 40101
            : httpStatus === 403
              ? 40301
              : httpStatus === 404
                ? 40401
                : httpStatus === 409
                  ? 40901
                  : httpStatus === 413
                    ? 41301
                    : httpStatus === 415
                      ? 41501
                      : httpStatus === 429
                        ? 42901
                        : 50000
      const traceId = error.response?.headers?.['x-trace-id'] as string | undefined
      // 没有业务信封时走中文默认文案，不把 Axios 的英文 error.message 暴露给用户
      const err = handleBusinessError(fallbackCode, undefined, traceId, httpStatus, silentError)
      return Promise.reject(err)
    }

    const networkMsg =
      error.code === 'ECONNABORTED'
        ? '请求超时，请检查网络后重试'
        : '网络异常，无法连接服务，请检查网络后重试'
    const err = new ApiError(networkMsg, 50000)
    if (!silentError) {
      showErrorMessage(networkMsg)
    }
    return Promise.reject(err)
  },
)

export const http = {
  get<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
    return instance.get(url, config) as unknown as Promise<T>
  },
  post<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
    return instance.post(url, data, config) as unknown as Promise<T>
  },
  put<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
    return instance.put(url, data, config) as unknown as Promise<T>
  },
  patch<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
    return instance.patch(url, data, config) as unknown as Promise<T>
  },
  delete<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
    return instance.delete(url, config) as unknown as Promise<T>
  },
}

/**
 * Clean presigned PUT upload directly to RustFS/S3 without Authorization or X-Trace-Id headers.
 */
export async function uploadToPresignedUrl(
  url: string,
  file: File,
  onProgress?: (percent: number) => void,
  headers?: Record<string, string>,
): Promise<void> {
  const uploadHeaders: Record<string, string> = {
    'Content-Type': file.type || 'application/octet-stream',
    ...(headers || {}),
  }
  await axios.put(url, file, {
    headers: uploadHeaders,
    timeout: 0,
    onUploadProgress: (evt) => {
      if (onProgress && evt.total && evt.total > 0) {
        onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)))
      }
    },
  })
}
