import { computed, ref } from 'vue'

export type ThemeMode = 'auto' | 'light' | 'dark'
export type ResolvedTheme = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'gis_console_theme_v3'
const SYSTEM_DARK_QUERY = '(prefers-color-scheme: dark)'

function readSystemTheme(): ResolvedTheme {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return 'dark'
  }
  return window.matchMedia(SYSTEM_DARK_QUERY).matches ? 'dark' : 'light'
}

function readStoredTheme(): ThemeMode {
  if (typeof window === 'undefined') return 'auto'
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (saved === 'auto' || saved === 'light' || saved === 'dark') return saved
  } catch {
    // localStorage 不可用时回退默认跟随系统主题
  }
  return 'auto'
}

function applyResolvedTheme(mode: ThemeMode, resolved: ResolvedTheme): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.classList.toggle('light', resolved === 'light')
  root.classList.toggle('dark', resolved === 'dark')
  root.dataset.theme = resolved
  root.dataset.themeMode = mode
  root.style.colorScheme = resolved
}

function resolveTheme(mode: ThemeMode, system: ResolvedTheme): ResolvedTheme {
  return mode === 'auto' ? system : mode
}

function saveStoredTheme(mode: ThemeMode): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode)
  } catch {
    // ignore storage errors
  }
}

const systemTheme = ref<ResolvedTheme>('dark')
const themeMode = ref<ThemeMode>('auto')

if (typeof window !== 'undefined') {
  systemTheme.value = readSystemTheme()
  themeMode.value = readStoredTheme()
  applyResolvedTheme(themeMode.value, resolveTheme(themeMode.value, systemTheme.value))

  if (typeof window.matchMedia === 'function') {
    const mediaQuery = window.matchMedia(SYSTEM_DARK_QUERY)
    const handleSystemThemeChange = (event: MediaQueryListEvent): void => {
      systemTheme.value = event.matches ? 'dark' : 'light'
      if (themeMode.value === 'auto') {
        applyResolvedTheme(themeMode.value, systemTheme.value)
      }
    }
    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', handleSystemThemeChange)
    } else if (typeof mediaQuery.addListener === 'function') {
      mediaQuery.addListener(handleSystemThemeChange)
    }
  }
}

/**
 * 全局主题：跟随系统（默认）、浅色工作台与深色精密科技风指挥台。
 * 偏好保存在 localStorage（gis_console_theme_v3），系统主题变更时仅在 auto 模式下实时同步 DOM，
 * 同步切换 html.dark / html.light、data-theme、data-theme-mode 与 color-scheme。
 */
export function useTheme() {
  const resolvedTheme = computed<ResolvedTheme>(() =>
    resolveTheme(themeMode.value, systemTheme.value),
  )
  const isLight = computed(() => resolvedTheme.value === 'light')
  const isDark = computed(() => resolvedTheme.value === 'dark')
  const isAuto = computed(() => themeMode.value === 'auto')

  function setTheme(mode: ThemeMode): void {
    themeMode.value = mode
    saveStoredTheme(mode)
    applyResolvedTheme(mode, resolveTheme(mode, systemTheme.value))
  }

  function toggleTheme(): void {
    if (themeMode.value === 'auto') {
      setTheme('light')
    } else if (themeMode.value === 'light') {
      setTheme('dark')
    } else {
      setTheme('auto')
    }
  }

  return {
    themeMode,
    resolvedTheme,
    systemTheme,
    isLight,
    isDark,
    isAuto,
    setTheme,
    toggleTheme,
  }
}
