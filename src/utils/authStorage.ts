const TOKEN_KEY = 'gis_console_access_token'
const EXPIRES_AT_KEY = 'gis_console_token_expires_at'

export interface StoredAuth {
  token: string
  expiresAt: number
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function getStoredExpiresAt(): number | null {
  try {
    const raw = localStorage.getItem(EXPIRES_AT_KEY)
    if (!raw) return null
    const parsed = Number(raw)
    return Number.isFinite(parsed) ? parsed : null
  } catch {
    return null
  }
}

export function setStoredAuth(token: string, expiresInSeconds: number): number {
  const expiresAt = Date.now() + Math.max(0, expiresInSeconds) * 1000
  try {
    localStorage.setItem(TOKEN_KEY, token)
    localStorage.setItem(EXPIRES_AT_KEY, String(expiresAt))
  } catch {
    // ignore storage errors
  }
  return expiresAt
}

export function clearStoredAuth(): void {
  try {
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(EXPIRES_AT_KEY)
  } catch {
    // ignore storage errors
  }
}

export function isTokenExpired(expiresAt: number | null): boolean {
  if (!expiresAt) return true
  return Date.now() >= expiresAt
}

export function hasValidStoredToken(): boolean {
  const token = getStoredToken()
  const expiresAt = getStoredExpiresAt()
  return Boolean(token && !isTokenExpired(expiresAt))
}
