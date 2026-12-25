<script setup lang="ts">
import { computed, h } from 'vue'
import { NButton, NDropdown, NIcon, type DropdownOption } from 'naive-ui'
import { CheckmarkOutline, DesktopOutline, MoonOutline, SunnyOutline } from '@vicons/ionicons5'
import { useTheme, type ThemeMode } from '@/composables/useTheme'

defineOptions({
  inheritAttrs: false,
})

const { themeMode, systemTheme, setTheme } = useTheme()

const triggerIcon = computed(() => {
  if (themeMode.value === 'light') return SunnyOutline
  if (themeMode.value === 'dark') return MoonOutline
  return DesktopOutline
})

const triggerLabel = computed(() => {
  if (themeMode.value === 'light') return '浅色主题'
  if (themeMode.value === 'dark') return '深色主题'
  return '跟随系统'
})

const triggerTitle = computed(() => {
  const sysText = systemTheme.value === 'light' ? '浅色' : '深色'
  if (themeMode.value === 'auto') {
    return `主题模式：跟随系统（当前${sysText}），点击切换`
  }
  return `主题模式：${triggerLabel.value}，点击切换`
})

function renderOptionLabel(text: string, mode: ThemeMode) {
  const selected = themeMode.value === mode
  return () =>
    h(
      'span',
      {
        class: 'flex items-center justify-between gap-4 min-w-[148px]',
        style: selected ? 'font-weight: 600;' : undefined,
      },
      [
        h('span', null, text),
        selected
          ? h(
              NIcon,
              { size: 15 },
              { default: () => h(CheckmarkOutline) },
            )
          : null,
      ],
    )
}

function renderIcon(icon: typeof DesktopOutline) {
  return () => h(NIcon, null, { default: () => h(icon) })
}

const dropdownOptions = computed<DropdownOption[]>(() => {
  const sysText = systemTheme.value === 'light' ? '浅色' : '深色'
  return [
    {
      key: 'auto',
      label: renderOptionLabel(`跟随系统（当前${sysText}）`, 'auto'),
      icon: renderIcon(DesktopOutline),
    },
    {
      key: 'light',
      label: renderOptionLabel('浅色主题', 'light'),
      icon: renderIcon(SunnyOutline),
    },
    {
      key: 'dark',
      label: renderOptionLabel('深色主题', 'dark'),
      icon: renderIcon(MoonOutline),
    },
  ]
})

function handleSelect(key: string | number): void {
  if (key === 'auto' || key === 'light' || key === 'dark') {
    setTheme(key)
  }
}
</script>

<template>
  <NDropdown
    trigger="click"
    placement="bottom-end"
    :options="dropdownOptions"
    @select="handleSelect"
  >
    <NButton
      v-bind="$attrs"
      size="small"
      secondary
      :title="triggerTitle"
      :aria-label="triggerTitle"
    >
      <template #icon>
        <NIcon><component :is="triggerIcon" /></NIcon>
      </template>
      <span class="hidden sm:inline">{{ triggerLabel }}</span>
    </NButton>
  </NDropdown>
</template>
