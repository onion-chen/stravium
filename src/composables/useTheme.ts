import { computed, ref } from 'vue'

export type ThemeMode = 'dark' | 'light'

export const THEME_STORAGE_KEY = 'gis_console_theme_v3'

function readStoredTheme(): ThemeMode {
  if (typeof window === 'undefined') return 'dark'
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // localStorage 不可用时回退默认深色精密科技风主题
  }
  return 'dark'
}

function applyTheme(mode: ThemeMode): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.classList.toggle('light', mode === 'light')
  root.classList.toggle('dark', mode === 'dark')
  root.dataset.theme = mode
  root.style.colorScheme = mode
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode)
  } catch {
    // ignore storage errors
  }
}

const themeMode = ref<ThemeMode>('dark')
if (typeof window !== 'undefined') {
  themeMode.value = readStoredTheme()
  applyTheme(themeMode.value)
}

/**
 * 全局主题：深色精密科技风指挥台（默认）与浅色极简工作台。
 * 状态保存在 localStorage（gis_console_theme_v3），同步切换 html.dark / html.light 与 color-scheme。
 */
export function useTheme() {
  const isLight = computed(() => themeMode.value === 'light')

  function setTheme(mode: ThemeMode): void {
    themeMode.value = mode
    applyTheme(mode)
  }

  function toggleTheme(): void {
    setTheme(themeMode.value === 'light' ? 'dark' : 'light')
  }

  return { themeMode, isLight, setTheme, toggleTheme }
}
