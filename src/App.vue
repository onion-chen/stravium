<script setup lang="ts">
import {
  NConfigProvider,
  NDialogProvider,
  NMessageProvider,
  NNotificationProvider,
  darkTheme,
  dateZhCN,
  lightTheme,
  zhCN,
  type GlobalThemeOverrides,
} from 'naive-ui'
import { RouterView } from 'vue-router'
import { useTheme } from '@/composables/useTheme'

const { isLight } = useTheme()

const sharedCommon = {
  borderRadius: '10px',
  fontFamily:
    '"Inter", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
  fontFamilyMono:
    '"JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
}

/** 深色精密科技风主题（默认）：深空黑曜石 + 电光青蓝 HUD */
const darkThemeOverrides: GlobalThemeOverrides = {
  common: {
    ...sharedCommon,
    baseColor: '#040711',
    primaryColor: '#00e5ff',
    primaryColorHover: '#38efff',
    primaryColorPressed: '#06b6d4',
    primaryColorSuppl: '#22d3ee',
    infoColor: '#38bdf8',
    infoColorHover: '#7dd3fc',
    infoColorPressed: '#0284c7',
    successColor: '#10b981',
    successColorHover: '#34d399',
    successColorPressed: '#059669',
    warningColor: '#f59e0b',
    warningColorHover: '#fbbf24',
    warningColorPressed: '#d97706',
    errorColor: '#f43f5e',
    errorColorHover: '#fb7185',
    errorColorPressed: '#e11d48',
    bodyColor: '#040711',
    cardColor: '#0b1426',
    modalColor: '#091224',
    popoverColor: '#0d1930',
    tableColor: '#0a1222',
    tableHeaderColor: '#0f1c34',
    inputColor: '#060d1b',
    inputColorDisabled: '#091222',
    borderColor: 'rgba(56, 189, 248, 0.16)',
    dividerColor: 'rgba(56, 189, 248, 0.12)',
    textColorBase: '#f1f5f9',
    textColor1: '#f8fafc',
    textColor2: '#cbd5e1',
    textColor3: '#94a3b8',
    placeholderColor: '#64748b',
  },
  Layout: {
    color: '#040711',
    siderColor: '#070d1c',
    headerColor: 'rgba(7, 13, 28, 0.78)',
    siderBorderColor: 'rgba(56, 189, 248, 0.14)',
    headerBorderColor: 'rgba(56, 189, 248, 0.14)',
  },
  Card: {
    color: 'rgba(11, 20, 38, 0.82)',
    borderColor: 'rgba(56, 189, 248, 0.16)',
    borderRadius: '12px',
    titleTextColor: '#f8fafc',
  },
  DataTable: {
    thColor: 'rgba(15, 28, 52, 0.9)',
    tdColor: 'rgba(9, 17, 34, 0.72)',
    tdColorHover: 'rgba(0, 229, 255, 0.08)',
    borderColor: 'rgba(56, 189, 248, 0.1)',
    thTextColor: '#94a3b8',
    tdTextColor: '#e2e8f0',
    thFontWeight: '600',
  },
  Menu: {
    itemTextColor: '#94a3b8',
    itemIconColor: '#64748b',
    itemTextColorHover: '#f1f5f9',
    itemIconColorHover: '#22d3ee',
    itemTextColorActive: '#00e5ff',
    itemIconColorActive: '#00e5ff',
    itemTextColorActiveHover: '#67e8f9',
    itemIconColorActiveHover: '#67e8f9',
    itemColorActive: 'rgba(0, 229, 255, 0.11)',
    itemColorActiveHover: 'rgba(0, 229, 255, 0.16)',
    itemColorHover: 'rgba(56, 189, 248, 0.07)',
    dividerColor: 'rgba(56, 189, 248, 0.12)',
    borderRadius: '8px',
  },
  Button: {
    textColorPrimary: '#03121c',
    textColorHoverPrimary: '#03121c',
    textColorPressedPrimary: '#03121c',
    textColorFocusPrimary: '#03121c',
    colorPrimary: '#00e5ff',
    colorHoverPrimary: '#38efff',
    colorPressedPrimary: '#06b6d4',
    colorFocusPrimary: '#38efff',
    borderPrimary: '1px solid rgba(0, 229, 255, 0.75)',
    borderRadiusMedium: '8px',
  },
  Drawer: {
    color: '#081020',
    headerBorderBottom: '1px solid rgba(56, 189, 248, 0.14)',
    titleTextColor: '#f8fafc',
  },
  Descriptions: {
    thColor: '#0f1c34',
    tdColor: '#091224',
    borderColor: 'rgba(56, 189, 248, 0.14)',
    thTextColor: '#94a3b8',
    tdTextColor: '#e2e8f0',
  },
  Tabs: {
    colorSegment: '#060d1b',
    tabColorSegment: 'rgba(0, 229, 255, 0.14)',
    tabTextColorActiveSegment: '#00e5ff',
    tabTextColorSegment: '#94a3b8',
    tabTextColorHoverSegment: '#f1f5f9',
  },
  Modal: {
    color: '#091224',
    textColor: '#e2e8f0',
  },
  Tooltip: {
    color: '#0f1d36',
    textColor: '#f1f5f9',
  },
}

/** 浅色精密科技风主题（晨光实验室）：瓷白磨砂玻璃 + 钴蓝/青色电光点缀 */
const lightThemeOverrides: GlobalThemeOverrides = {
  common: {
    ...sharedCommon,
    baseColor: '#f4f7fb',
    primaryColor: '#2563eb',
    primaryColorHover: '#1d4ed8',
    primaryColorPressed: '#1e40af',
    primaryColorSuppl: '#06b6d4',
    infoColor: '#0284c7',
    infoColorHover: '#0ea5e9',
    infoColorPressed: '#0369a1',
    successColor: '#059669',
    successColorHover: '#10b981',
    successColorPressed: '#047857',
    warningColor: '#d97706',
    warningColorHover: '#f59e0b',
    warningColorPressed: '#b45309',
    errorColor: '#e11d48',
    errorColorHover: '#f43f5e',
    errorColorPressed: '#be123c',
    bodyColor: '#f4f7fb',
    cardColor: 'rgba(255, 255, 255, 0.9)',
    modalColor: 'rgba(255, 255, 255, 0.96)',
    popoverColor: 'rgba(255, 255, 255, 0.96)',
    tableColor: 'rgba(255, 255, 255, 0.85)',
    tableHeaderColor: '#f1f5f9',
    inputColor: 'rgba(255, 255, 255, 0.94)',
    inputColorDisabled: '#eef2f7',
    borderColor: 'rgba(148, 163, 184, 0.28)',
    dividerColor: 'rgba(148, 163, 184, 0.22)',
    textColorBase: '#0f172a',
    textColor1: '#0f172a',
    textColor2: '#334155',
    textColor3: '#64748b',
    placeholderColor: '#94a3b8',
  },
  Layout: {
    color: '#f4f7fb',
    siderColor: 'rgba(255, 255, 255, 0.88)',
    headerColor: 'rgba(255, 255, 255, 0.82)',
    siderBorderColor: 'rgba(148, 163, 184, 0.22)',
    headerBorderColor: 'rgba(148, 163, 184, 0.22)',
  },
  Card: {
    color: 'rgba(255, 255, 255, 0.9)',
    borderColor: 'rgba(148, 163, 184, 0.28)',
    borderRadius: '12px',
    titleTextColor: '#0f172a',
  },
  DataTable: {
    thColor: '#f1f5f9',
    tdColor: 'rgba(255, 255, 255, 0.82)',
    tdColorHover: 'rgba(37, 99, 235, 0.05)',
    borderColor: 'rgba(148, 163, 184, 0.2)',
    thTextColor: '#475569',
    tdTextColor: '#0f172a',
    thFontWeight: '600',
  },
  Menu: {
    itemTextColor: '#475569',
    itemIconColor: '#64748b',
    itemTextColorHover: '#0f172a',
    itemIconColorHover: '#2563eb',
    itemTextColorActive: '#1d4ed8',
    itemIconColorActive: '#2563eb',
    itemTextColorActiveHover: '#1e40af',
    itemIconColorActiveHover: '#1d4ed8',
    itemColorActive: 'rgba(37, 99, 235, 0.09)',
    itemColorActiveHover: 'rgba(37, 99, 235, 0.14)',
    itemColorHover: 'rgba(37, 99, 235, 0.05)',
    dividerColor: 'rgba(148, 163, 184, 0.2)',
    borderRadius: '8px',
  },
  Button: {
    textColorPrimary: '#ffffff',
    textColorHoverPrimary: '#ffffff',
    textColorPressedPrimary: '#ffffff',
    textColorFocusPrimary: '#ffffff',
    colorPrimary: '#2563eb',
    colorHoverPrimary: '#1d4ed8',
    colorPressedPrimary: '#1e40af',
    colorFocusPrimary: '#2563eb',
    borderPrimary: '1px solid #2563eb',
    borderRadiusMedium: '8px',
  },
  Drawer: {
    color: 'rgba(255, 255, 255, 0.96)',
    headerBorderBottom: '1px solid rgba(148, 163, 184, 0.22)',
    titleTextColor: '#0f172a',
  },
  Descriptions: {
    thColor: '#f1f5f9',
    tdColor: '#ffffff',
    borderColor: 'rgba(148, 163, 184, 0.22)',
    thTextColor: '#475569',
    tdTextColor: '#0f172a',
  },
  Tabs: {
    colorSegment: '#eef2f7',
    tabColorSegment: '#ffffff',
    tabTextColorActiveSegment: '#2563eb',
    tabTextColorSegment: '#475569',
    tabTextColorHoverSegment: '#0f172a',
  },
  Modal: {
    color: 'rgba(255, 255, 255, 0.96)',
    textColor: '#0f172a',
  },
  Tooltip: {
    color: '#0f172a',
    textColor: '#f8fafc',
  },
}
</script>

<template>
  <NConfigProvider
    :theme="isLight ? lightTheme : darkTheme"
    :data-theme="isLight ? 'light' : 'dark'"
    :locale="zhCN"
    :date-locale="dateZhCN"
    :theme-overrides="isLight ? lightThemeOverrides : darkThemeOverrides"
  >
    <NMessageProvider>
      <NDialogProvider>
        <NNotificationProvider>
          <RouterView v-slot="{ Component, route }">
            <Transition name="gis-root-fade" mode="out-in">
              <div :key="route.matched[0]?.path || route.path" class="h-full">
                <component :is="Component" />
              </div>
            </Transition>
          </RouterView>
        </NNotificationProvider>
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
