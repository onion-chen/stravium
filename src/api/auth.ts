import { http } from '@/utils/http'
import type {
  AdminUser,
  CaptchaResponse,
  LoginRequest,
  LoginResponse,
} from '@/types/domain'
import type { PingStatusView } from '@/types/api'

export function fetchCaptcha(): Promise<CaptchaResponse> {
  return http.get<CaptchaResponse>('/api/v1/auth/captcha', {
    skipAuth: true,
    silentError: true,
  })
}

export function login(payload: LoginRequest): Promise<LoginResponse> {
  return http.post<LoginResponse>('/api/v1/auth/login', payload, {
    skipAuth: true,
    silentError: true,
  })
}

export function getMe(): Promise<AdminUser> {
  return http.get<AdminUser>('/api/v1/auth/me', {
    silentError: true,
  })
}

export function ping(): Promise<PingStatusView> {
  return http.get<PingStatusView>('/api/v1/ping', {
    skipAuth: true,
    silentError: true,
    timeout: 5000,
  })
}
