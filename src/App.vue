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
  borderRadius: '6px',
  fontFamily:
    '"Fira Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
  fontFamilyMono:
    '"Fira Code", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
}

/** 深色主题（默认）：深空 HUD + 青色霓虹 */
const darkThemeOverrides: GlobalThemeOverrides = {
  common: {
    ...sharedCommon,
    baseColor: '#070b14',
    primaryColor: '#22d3ee',
    primaryColorHover: '#38bdf8',
    primaryColorPressed: '#06b6d4',
    primaryColorSuppl: '#0ea5e9',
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
    bodyColor: '#070b14',
    cardColor: '#10192c',
    modalColor: '#0e172a',
    popoverColor: '#111c33',
    tableColor: '#0e1729',
    tableHeaderColor: '#132038',
    inputColor: '#09111f',
    inputColorDisabled: '#0c1526',
    borderColor: 'rgba(56, 189, 248, 0.18)',
    dividerColor: 'rgba(56, 189, 248, 0.12)',
    textColorBase: '#f1f5f9',
    textColor1: '#f1f5f9',
    textColor2: '#cbd5e1',
    textColor3: '#94a3b8',
    placeholderColor: '#7c8fa8',
  },
  Layout: {
    color: '#070b14',
    siderColor: '#0a1020',
    headerColor: 'rgba(10, 16, 32, 0.88)',
    siderBorderColor: 'rgba(56, 189, 248, 0.16)',
    headerBorderColor: 'rgba(56, 189, 248, 0.16)',
  },
  Card: {
    color: '#10192c',
    borderColor: 'rgba(56, 189, 248, 0.16)',
    borderRadius: '8px',
    titleTextColor: '#f1f5f9',
  },
  DataTable: {
    thColor: '#121f36',
    tdColor: '#0e1729',
    tdColorHover: 'rgba(34, 211, 238, 0.08)',
    borderColor: 'rgba(56, 189, 248, 0.12)',
    thTextColor: '#94a3b8',
    tdTextColor: '#e2e8f0',
    thFontWeight: '600',
  },
  Menu: {
    itemTextColor: '#94a3b8',
    itemIconColor: '#64748b',
    itemTextColorHover: '#e2e8f0',
    itemIconColorHover: '#22d3ee',
    itemTextColorActive: '#22d3ee',
    itemIconColorActive: '#22d3ee',
    itemTextColorActiveHover: '#67e8f9',
    itemIconColorActiveHover: '#67e8f9',
    itemColorActive: 'rgba(34, 211, 238, 0.12)',
    itemColorActiveHover: 'rgba(34, 211, 238, 0.18)',
    itemColorHover: 'rgba(56, 189, 248, 0.08)',
    dividerColor: 'rgba(56, 189, 248, 0.12)',
  },
  Button: {
    textColorPrimary: '#06131f',
    textColorHoverPrimary: '#06131f',
    textColorPressedPrimary: '#06131f',
    textColorFocusPrimary: '#06131f',
    colorPrimary: '#22d3ee',
    colorHoverPrimary: '#38bdf8',
    colorPressedPrimary: '#06b6d4',
    colorFocusPrimary: '#38bdf8',
    borderPrimary: '1px solid rgba(34, 211, 238, 0.7)',
  },
  Drawer: {
    color: '#0c1424',
    headerBorderBottom: '1px solid rgba(56, 189, 248, 0.16)',
    titleTextColor: '#f1f5f9',
  },
  Descriptions: {
    thColor: '#121f36',
    tdColor: '#0c1424',
    borderColor: 'rgba(56, 189, 248, 0.14)',
    thTextColor: '#94a3b8',
    tdTextColor: '#e2e8f0',
  },
  Tabs: {
    colorSegment: '#09111f',
    tabColorSegment: 'rgba(34, 211, 238, 0.16)',
    tabTextColorActiveSegment: '#22d3ee',
    tabTextColorSegment: '#94a3b8',
    tabTextColorHoverSegment: '#e2e8f0',
  },
  Modal: {
    color: '#0e172a',
    textColor: '#e2e8f0',
  },
}

/** 白色主题：浅色蓝白底 + 深青强调色，保留 HUD 角标与细网格语言 */
const lightThemeOverrides: GlobalThemeOverrides = {
  common: {
    ...sharedCommon,
    baseColor: '#ffffff',
    primaryColor: '#0891b2',
    primaryColorHover: '#06b6d4',
    primaryColorPressed: '#0e7490',
    primaryColorSuppl: '#22d3ee',
    infoColor: '#0284c7',
    infoColorHover: '#0ea5e9',
    infoColorPressed: '#0369a1',
    successColor: '#059669',
    successColorHover: '#10b981',
    successColorPressed: '#047857',
    warningColor: '#b45309',
    warningColorHover: '#d97706',
    warningColorPressed: '#92400e',
    errorColor: '#dc2626',
    errorColorHover: '#ef4444',
    errorColorPressed: '#b91c1c',
    bodyColor: '#f2f6fb',
    cardColor: '#ffffff',
    modalColor: '#ffffff',
    popoverColor: '#ffffff',
    tableColor: '#ffffff',
    tableHeaderColor: '#f7fafc',
    inputColor: '#ffffff',
    inputColorDisabled: '#f1f5f9',
    borderColor: 'rgba(8, 145, 178, 0.20)',
    dividerColor: 'rgba(15, 23, 42, 0.08)',
    textColorBase: '#0f172a',
    textColor1: '#0f172a',
    textColor2: '#334155',
    textColor3: '#64748b',
    placeholderColor: '#94a3b8',
  },
  Layout: {
    color: '#f2f6fb',
    siderColor: '#ffffff',
    headerColor: 'rgba(255, 255, 255, 0.88)',
    siderBorderColor: 'rgba(8, 145, 178, 0.14)',
    headerBorderColor: 'rgba(8, 145, 178, 0.14)',
  },
  Card: {
    color: '#ffffff',
    borderColor: 'rgba(8, 145, 178, 0.16)',
    borderRadius: '8px',
    titleTextColor: '#0f172a',
  },
  DataTable: {
    thColor: '#f7fafc',
    tdColor: '#ffffff',
    tdColorHover: 'rgba(8, 145, 178, 0.05)',
    borderColor: 'rgba(15, 23, 42, 0.07)',
    thTextColor: '#475569',
    tdTextColor: '#1e293b',
    thFontWeight: '600',
  },
  Menu: {
    itemTextColor: '#475569',
    itemIconColor: '#64748b',
    itemTextColorHover: '#0f172a',
    itemIconColorHover: '#0891b2',
    itemTextColorActive: '#0e7490',
    itemIconColorActive: '#0e7490',
    itemTextColorActiveHover: '#155e75',
    itemIconColorActiveHover: '#155e75',
    itemColorActive: 'rgba(8, 145, 178, 0.10)',
    itemColorActiveHover: 'rgba(8, 145, 178, 0.14)',
    itemColorHover: 'rgba(8, 145, 178, 0.06)',
    dividerColor: 'rgba(15, 23, 42, 0.08)',
  },
  Button: {
    textColorPrimary: '#ffffff',
    textColorHoverPrimary: '#ffffff',
    textColorPressedPrimary: '#ffffff',
    textColorFocusPrimary: '#ffffff',
    colorPrimary: '#0891b2',
    colorHoverPrimary: '#06b6d4',
    colorPressedPrimary: '#0e7490',
    colorFocusPrimary: '#06b6d4',
    borderPrimary: '1px solid rgba(8, 145, 178, 0.72)',
  },
  Drawer: {
    color: '#ffffff',
    headerBorderBottom: '1px solid rgba(15, 23, 42, 0.08)',
    titleTextColor: '#0f172a',
  },
  Descriptions: {
    thColor: '#f7fafc',
    tdColor: '#ffffff',
    borderColor: 'rgba(15, 23, 42, 0.08)',
    thTextColor: '#475569',
    tdTextColor: '#1e293b',
  },
  Tabs: {
    colorSegment: '#eef3f8',
    tabColorSegment: 'rgba(8, 145, 178, 0.12)',
    tabTextColorActiveSegment: '#0e7490',
    tabTextColorSegment: '#475569',
    tabTextColorHoverSegment: '#0f172a',
  },
  Modal: {
    color: '#ffffff',
    textColor: '#1e293b',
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
