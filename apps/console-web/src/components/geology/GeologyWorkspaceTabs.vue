<script setup lang="ts">
import type { Component } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { NIcon } from 'naive-ui'
import {
  ColorPaletteOutline,
  LayersOutline,
  PrismOutline,
} from '@vicons/ionicons5'
import { geologyWorkspaceTarget } from '@/utils/geologyWorkspace'
import {
  GEOLOGY_WORKSPACE_ROUTES,
  type GeologyWorkspaceTabKey,
} from '@/utils/gisMeta'

/**
 * 地质模型工作区页签：数据集、地质建模与配色贴图共存于「数据集管理 → 地质模型」下，
 * 通过子路由切换，保证直接链接、浏览器前进后退与侧栏高亮一致。
 */
const props = defineProps<{
  active: GeologyWorkspaceTabKey
}>()

const route = useRoute()

interface WorkspaceTab {
  key: GeologyWorkspaceTabKey
  to: string
  label: string
  hint: string
  icon: Component
}

const TABS: WorkspaceTab[] = [
  {
    key: 'datasets',
    to: GEOLOGY_WORKSPACE_ROUTES.datasets,
    label: '数据集',
    hint: '列表 · 详情 · 发布',
    icon: LayersOutline,
  },
  {
    key: 'modeling',
    to: GEOLOGY_WORKSPACE_ROUTES.modeling,
    label: '地质建模',
    hint: '上传 · 质检 · 建模',
    icon: PrismOutline,
  },
  {
    key: 'styles',
    to: GEOLOGY_WORKSPACE_ROUTES.styles,
    label: '配色贴图',
    hint: '方案 · 贴图素材',
    icon: ColorPaletteOutline,
  },
]

/** 切换页签时保留 datasetId / folderId，避免丢失当前地质数据集与目录上下文。 */
function tabTarget(tab: WorkspaceTab) {
  return geologyWorkspaceTarget(tab.to, route.query)
}
</script>

<template>
  <section
    class="geology-workspace-switcher hud-card"
    aria-label="地质模型工作区"
    data-geology-workspace-switcher
  >
    <div class="geology-workspace-switcher__head">
      <span class="geology-workspace-switcher__crumb">
        <span>数据集管理</span>
        <span class="geology-workspace-switcher__sep" aria-hidden="true">/</span>
        <span>地质模型</span>
      </span>
      <span class="geology-workspace-switcher__meta">入库、建模与配色贴图在同一工作区完成</span>
    </div>

    <nav
      class="geology-workspace-tabs"
      aria-label="地质模型工作区页签"
      data-geology-workspace-tabs
      data-tour="geology-workspace-tabs"
    >
      <RouterLink
        v-for="tab in TABS"
        :key="tab.key"
        :to="tabTarget(tab)"
        class="geology-workspace-tab"
        :class="{ 'is-active': props.active === tab.key }"
        :aria-current="props.active === tab.key ? 'page' : undefined"
        :aria-label="`${tab.label}：${tab.hint}`"
        :data-geology-workspace-tab="tab.key"
        :data-geology-tab-active="props.active === tab.key ? 'true' : 'false'"
        :data-tour="`geology-workspace-tab-${tab.key}`"
      >
        <span class="geology-workspace-tab__icon" aria-hidden="true">
          <NIcon size="17"><component :is="tab.icon" /></NIcon>
        </span>
        <span class="geology-workspace-tab__text">
          <span class="geology-workspace-tab__label">{{ tab.label }}</span>
          <span class="geology-workspace-tab__hint">{{ tab.hint }}</span>
        </span>
      </RouterLink>
    </nav>
  </section>
</template>

<style scoped>
.geology-workspace-switcher {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 10px 12px 12px;
  border-radius: 12px;
}

.geology-workspace-switcher__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
  line-height: 1.4;
}

.geology-workspace-switcher__crumb {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  color: var(--gis-text-secondary);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.geology-workspace-switcher__sep {
  color: var(--gis-text-muted);
  opacity: 0.7;
}

.geology-workspace-switcher__meta {
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.geology-workspace-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  min-width: 0;
}

.geology-workspace-tab {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 9px;
  color: var(--gis-text-secondary);
  text-decoration: none;
  transition:
    background-color var(--gis-dur-fast) var(--gis-ease-out),
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    color var(--gis-dur-fast) var(--gis-ease-out),
    transform 140ms var(--gis-ease-out);
}

.geology-workspace-tab:hover {
  border-color: var(--gis-border);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.geology-workspace-tab:active {
  transform: scale(0.995);
}

.geology-workspace-tab:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.geology-workspace-tab.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  box-shadow: inset 0 1px 0 rgba(125, 211, 252, 0.14);
}

.geology-workspace-tab__icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card);
  color: var(--gis-text-secondary);
  transition:
    color var(--gis-dur-fast) var(--gis-ease-out),
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    background-color var(--gis-dur-fast) var(--gis-ease-out);
}

.geology-workspace-tab.is-active .geology-workspace-tab__icon {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.geology-workspace-tab__text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  text-align: left;
}

.geology-workspace-tab__label {
  overflow: hidden;
  color: var(--gis-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.geology-workspace-tab__hint {
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.geology-workspace-tab.is-active .geology-workspace-tab__hint {
  color: var(--gis-text-secondary);
}

@media (max-width: 640px) {
  .geology-workspace-switcher {
    padding: 8px;
  }

  .geology-workspace-switcher__meta {
    display: none;
  }

  .geology-workspace-tabs {
    gap: 4px;
  }

  .geology-workspace-tab {
    justify-content: center;
    gap: 0;
    padding: 8px 5px;
    text-align: center;
  }

  .geology-workspace-tab__icon,
  .geology-workspace-tab__hint {
    display: none;
  }

  .geology-workspace-tab__text {
    align-items: center;
    text-align: center;
  }

  .geology-workspace-tab__label {
    overflow: visible;
    font-size: 11.5px;
    line-height: 1.35;
    text-overflow: clip;
    white-space: normal;
  }
}

@media (prefers-reduced-motion: reduce) {
  .geology-workspace-tab,
  .geology-workspace-tab__icon {
    transition: none;
  }

  .geology-workspace-tab:active {
    transform: none;
  }
}
</style>
