<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import GeologyWorkspaceTabs from '@/components/geology/GeologyWorkspaceTabs.vue'
import type { GeologyWorkspaceTabKey } from '@/utils/gisMeta'

/**
 * 地质模型工作区（并入数据集管理）：
 * 同一入口下承载数据集列表、地质建模与配色贴图，各页签独立按需加载。
 */
const DatasetsView = defineAsyncComponent(() => import('@/views/DatasetsView.vue'))
const GeologyWizardView = defineAsyncComponent(() => import('@/views/GeologyWizardView.vue'))
const GeologyStylesView = defineAsyncComponent(() => import('@/views/GeologyStylesView.vue'))

const route = useRoute()

const activeTab = computed<GeologyWorkspaceTabKey>(() => {
  const tab = route.meta.geologyTab
  if (tab === 'modeling' || tab === 'styles') return tab
  return 'datasets'
})

const activeView = computed(() => {
  switch (activeTab.value) {
    case 'modeling':
      return GeologyWizardView
    case 'styles':
      return GeologyStylesView
    default:
      return DatasetsView
  }
})
</script>

<template>
  <div class="geology-workspace" :data-geology-workspace="activeTab">
    <GeologyWorkspaceTabs :active="activeTab" />
    <component :is="activeView" :key="activeTab" />
  </div>
</template>

<style scoped>
.geology-workspace {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  max-width: 100%;
}
</style>
