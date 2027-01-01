<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { NIcon } from 'naive-ui'
import { ChevronDownOutline, ListOutline } from '@vicons/ionicons5'
import { getLayerLegend } from '@/api/layers'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import type { GisLayerLegendItem, GisLayerLegendView } from '@/types/domain'

const LEGEND_SUPPORTED_SERVICES = new Set(['wms_wmts', 'mvt', 'wfs'])

const props = defineProps<{
  layers: WorkbenchLayerItem[]
}>()

const expanded = ref(false)
const cache = reactive<Record<string, GisLayerLegendView | null>>({})
let requestToken = 0

function handleLegendKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && expanded.value) {
    expanded.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleLegendKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleLegendKeydown)
})

const candidateLayers = computed(() =>
  props.layers.filter(
    (layer) =>
      layer.visible !== false &&
      LEGEND_SUPPORTED_SERVICES.has(layer.serviceType) &&
      layer.id > 0,
  ),
)

function cacheKey(layer: WorkbenchLayerItem): string {
  return `${layer.id}:${layer.styleVersion ?? 0}`
}

watch(
  () => candidateLayers.value.map((layer) => cacheKey(layer)).join('|'),
  async () => {
    const token = ++requestToken
    const missing = candidateLayers.value.filter((layer) => !(cacheKey(layer) in cache))
    if (missing.length === 0) return
    await Promise.all(
      missing.map(async (layer) => {
        const key = cacheKey(layer)
        try {
          const data = await getLayerLegend(layer.id, { silentError: true })
          if (token !== requestToken) return
          cache[key] = data && Array.isArray(data.items) && data.items.length > 0 ? data : null
        } catch {
          if (token !== requestToken) return
          cache[key] = null
        }
      }),
    )
  },
  { immediate: true },
)

const legendEntries = computed<GisLayerLegendView[]>(() => {
  const out: GisLayerLegendView[] = []
  for (const layer of candidateLayers.value) {
    const entry = cache[cacheKey(layer)]
    if (entry && entry.items.length > 0) out.push(entry)
  }
  return out
})

function swatchStyle(item: GisLayerLegendItem): Record<string, string> {
  const fill = item.fillColor || item.strokeColor || '#3B82F6'
  const stroke = item.strokeColor || item.fillColor || '#1D4ED8'
  const opacity =
    typeof item.fillOpacity === 'number' && Number.isFinite(item.fillOpacity)
      ? Math.min(1, Math.max(0.15, item.fillOpacity))
      : 1
  if (item.geometryHint === 'line') {
    return {
      height: '3px',
      borderRadius: '2px',
      background: stroke,
      border: 'none',
    }
  }
  if (item.geometryHint === 'point') {
    return {
      width: '10px',
      height: '10px',
      borderRadius: item.pointShape === 'square' ? '2px' : '9999px',
      background: fill,
      opacity: String(opacity),
      border: `1.5px solid ${stroke}`,
    }
  }
  return {
    background: fill,
    opacity: String(opacity),
    border: `1.5px solid ${stroke}`,
    borderRadius: item.geometryHint === 'raster' ? '2px' : '3px',
  }
}
</script>

<template>
  <div v-if="legendEntries.length > 0" class="legend-widget" data-preview-legend>
    <div v-if="expanded" class="legend-panel">
      <div
        v-for="entry in legendEntries"
        :key="`${entry.layerId}-${entry.styleVersion}`"
        class="legend-group"
      >
        <div class="legend-group-title" :title="entry.name">{{ entry.name }}</div>
        <div class="legend-items">
          <div
            v-for="(item, idx) in entry.items"
            :key="`${entry.layerId}-${idx}`"
            class="legend-row"
          >
            <span class="legend-swatch-wrap">
              <span class="legend-swatch" :style="swatchStyle(item)" />
            </span>
            <span class="legend-label" :title="item.label">{{ item.label }}</span>
          </div>
        </div>
      </div>
    </div>

    <button
      type="button"
      class="legend-toggle"
      :aria-expanded="expanded ? 'true' : 'false'"
      @click="expanded = !expanded"
    >
      <NIcon size="14" aria-hidden="true"><ListOutline /></NIcon>
      <span>图例</span>
      <NIcon
        v-if="expanded"
        size="13"
        class="legend-chevron"
        aria-hidden="true"
      >
        <ChevronDownOutline />
      </NIcon>
    </button>
  </div>
</template>

<style scoped>
.legend-widget {
  position: absolute;
  right: 14px;
  bottom: 14px;
  z-index: 20;
  height: auto;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  justify-content: flex-end;
  gap: 6px;
  pointer-events: none;
}

.legend-toggle,
.legend-panel {
  pointer-events: auto;
  border: 1px solid var(--pv-border, rgba(148, 163, 184, 0.25));
  background: var(--pv-panel-bg, rgba(15, 23, 42, 0.88));
  color: var(--pv-text, #e2e8f0);
  backdrop-filter: blur(10px);
  box-shadow: 0 8px 24px rgba(2, 6, 23, 0.24);
}

.legend-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.legend-toggle:hover {
  border-color: var(--gis-accent, #38bdf8);
}

.legend-chevron {
  opacity: 0.75;
}

.legend-panel {
  width: min(240px, 42vw);
  max-height: min(260px, calc(100vh - 220px));
  overflow-y: auto;
  padding: 10px;
  border-radius: 10px;
}

.legend-group + .legend-group {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--pv-border, rgba(148, 163, 184, 0.18));
}

.legend-group-title {
  margin-bottom: 6px;
  font-size: 11.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.legend-items {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  line-height: 1.3;
}

.legend-swatch-wrap {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  flex: none;
}

.legend-swatch {
  display: block;
  width: 12px;
  height: 12px;
}

.legend-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  opacity: 0.9;
}
</style>
