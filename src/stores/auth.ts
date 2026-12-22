import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import * as authApi from '@/api/auth'
import type { AdminUser, LoginRequest } from '@/types/domain'
import {
  clearStoredAuth,
  getStoredExpiresAt,
  getStoredToken,
  isTokenExpired,
  setStoredAuth,
} from '@/utils/authStorage'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(getStoredToken())
  const expiresAt = ref<number | null>(getStoredExpiresAt())
  const user = ref<AdminUser | null>(null)
  const meLoaded = ref(false)

  const isAuthenticated = computed(() => {
    return Boolean(token.value && !isTokenExpired(expiresAt.value))
  })

  async function login(payload: LoginRequest): Promise<void> {
    const res = await authApi.login(payload)
    const expiresIn = typeof res.expiresIn === 'number' && res.expiresIn > 0 ? res.expiresIn : 7200
    token.value = res.accessToken
    expiresAt.value = setStoredAuth(res.accessToken, expiresIn)
    meLoaded.value = false
    try {
      await fetchMe()
    } catch {
      user.value = { id: 0, username: payload.username, role: '' }
    }
  }

  async function fetchMe(): Promise<AdminUser> {
    const me = await authApi.getMe()
    user.value = me
    meLoaded.value = true
    return me
  }

  function logout(): void {
    token.value = null
    expiresAt.value = null
    user.value = null
    meLoaded.value = false
    clearStoredAuth()
  }

  function syncFromStorage(): void {
    token.value = getStoredToken()
    expiresAt.value = getStoredExpiresAt()
    if (!isAuthenticated.value) {
      user.value = null
      meLoaded.value = false
    }
  }

  return {
    token,
    expiresAt,
    user,
    meLoaded,
    isAuthenticated,
    login,
    fetchMe,
    logout,
    syncFromStorage,
  }
})
