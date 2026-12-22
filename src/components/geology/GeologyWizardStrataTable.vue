<script setup lang="ts">
import { computed } from 'vue'
import { NIcon } from 'naive-ui'
import { LayersOutline } from '@vicons/ionicons5'
import EmptyState from '@/components/EmptyState.vue'
import type { GeologyStratumSummary } from '@/types/geology'

/**
 * 质检地层摘要表（strataSummary）：
 * 8 列：stratumCode / stratumName / lithologyCode / occurrenceCount / boreholeCount /
 * avgThickness / minTopDepth / maxBottomDepth；首列粘性固定，窄屏内部横向滚动，不撑破页面。
 */
const props = defineProps<{
  rows: GeologyStratumSummary[]
}>()

const total = computed(() => props.rows.length)

function toFinite(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function fmt(value: unknown, digits = 2): string {
  const parsed = toFinite(value)
  if (parsed === null) return '—'
  const rounded = Number(parsed.toFixed(digits))
  return Number.isFinite(rounded) ? String(rounded) : String(parsed)
}

function fmtCount(value: unknown): string {
  const parsed = toFinite(value)
  return parsed === null ? '—' : String(Math.round(parsed))
}
</script>

<template>
  <section class="geo-strata" aria-label="地层摘要" data-stratum-summary>
    <div class="geo-strata__head">
      <div class="flex min-w-0 items-center gap-2">
        <span class="geo-strata__icon" aria-hidden="true">
          <NIcon size="16"><LayersOutline /></NIcon>
        </span>
        <div class="min-w-0">
          <h3 class="geo-strata__title">地层摘要</h3>
          <p class="geo-strata__sub">
            共 {{ total }} 个地层 · 来自质检结果 <code class="geo-strata__code">strataSummary</code>
          </p>
        </div>
      </div>
      <span class="geo-strata__hint">窄屏可左右滑动表格</span>
    </div>

    <div v-if="rows.length === 0" class="geo-strata__empty" data-stratum-summary-empty>
      <EmptyState
        text="暂无地层摘要数据"
        hint="质检响应未返回 strataSummary；可重新质检，或检查钻孔分层表是否包含有效地层记录。"
      />
    </div>

    <div
      v-else
      class="geo-table-wrap"
      tabindex="0"
      role="region"
      aria-label="地层摘要表格，可横向滚动"
      data-stratum-summary-table
    >
      <table class="geo-table">
        <thead>
          <tr>
            <th scope="col" class="is-sticky">
              <span class="geo-th__label">地层代号</span>
              <span class="geo-th__code">stratumCode</span>
            </th>
            <th scope="col">
              <span class="geo-th__label">地层名称</span>
              <span class="geo-th__code">stratumName</span>
            </th>
            <th scope="col">
              <span class="geo-th__label">岩性代码</span>
              <span class="geo-th__code">lithologyCode</span>
            </th>
            <th scope="col" class="is-num">
              <span class="geo-th__label">出现次数</span>
              <span class="geo-th__code">occurrenceCount</span>
            </th>
            <th scope="col" class="is-num">
              <span class="geo-th__label">涉及钻孔</span>
              <span class="geo-th__code">boreholeCount</span>
            </th>
            <th scope="col" class="is-num">
              <span class="geo-th__label">平均厚度 (m)</span>
              <span class="geo-th__code">avgThickness</span>
            </th>
            <th scope="col" class="is-num">
              <span class="geo-th__label">最小顶深 (m)</span>
              <span class="geo-th__code">minTopDepth</span>
            </th>
            <th scope="col" class="is-num">
              <span class="geo-th__label">最大底深 (m)</span>
              <span class="geo-th__code">maxBottomDepth</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(row, index) in rows"
            :key="`${row.stratumCode}-${index}`"
            data-stratum-summary-row
            :data-stratum-code="row.stratumCode"
          >
            <td class="is-sticky">
              <span class="geo-cell-code" :title="row.stratumCode">{{ row.stratumCode || '—' }}</span>
            </td>
            <td class="is-name">
              <span class="geo-cell-name" :title="row.stratumName">{{ row.stratumName || '—' }}</span>
            </td>
            <td>
              <code v-if="row.lithologyCode" class="geo-cell-lith" :title="row.lithologyCode">
                {{ row.lithologyCode }}
              </code>
              <span v-else class="geo-cell-empty">—</span>
            </td>
            <td class="is-num is-mono">{{ fmtCount(row.occurrenceCount) }}</td>
            <td class="is-num is-mono">{{ fmtCount(row.boreholeCount) }}</td>
            <td class="is-num is-mono">{{ fmt(row.avgThickness, 2) }}</td>
            <td class="is-num is-mono">{{ fmt(row.minTopDepth, 2) }}</td>
            <td class="is-num is-mono">{{ fmt(row.maxBottomDepth, 2) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.geo-strata {
  min-width: 0;
}

.geo-strata__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  margin-bottom: 8px;
}

.geo-strata__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex: none;
  border-radius: 8px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-accent);
}

.geo-strata__title {
  margin: 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--gis-text);
}

.geo-strata__sub {
  margin: 1px 0 0;
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.geo-strata__code {
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  color: var(--gis-text-secondary);
}

.geo-strata__hint {
  font-size: 10px;
  color: var(--gis-text-muted);
  white-space: nowrap;
}

.geo-strata__empty {
  border: 1px dashed var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
  padding: 2px 12px;
}

.geo-table-wrap {
  max-width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
  -webkit-overflow-scrolling: touch;
}

.geo-table-wrap:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.geo-table {
  width: 100%;
  min-width: 860px;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
}

.geo-table th {
  padding: 8px 10px;
  text-align: left;
  vertical-align: bottom;
  background: var(--gis-card-elevated);
  border-bottom: 1px solid var(--gis-border);
  white-space: nowrap;
}

.geo-table th.is-num {
  text-align: right;
}

.geo-th__label {
  display: block;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--gis-text);
}

.geo-th__code {
  display: block;
  margin-top: 1px;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 9px;
  font-weight: 400;
  line-height: 1.4;
  letter-spacing: 0.01em;
  color: var(--gis-text-muted);
}

.geo-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--gis-border);
  color: var(--gis-text);
  vertical-align: middle;
  white-space: nowrap;
  background: var(--gis-card);
}

.geo-table tbody tr:last-child td {
  border-bottom: none;
}

.geo-table tbody tr:hover td {
  background: var(--gis-accent-soft);
}

.geo-table th.is-sticky,
.geo-table td.is-sticky {
  position: sticky;
  left: 0;
  z-index: 2;
  min-width: 118px;
  max-width: 170px;
  box-shadow: 6px 0 10px -10px rgba(0, 0, 0, 0.55);
}

.geo-table th.is-sticky {
  z-index: 3;
  background: var(--gis-card-elevated);
}

.geo-table td.is-sticky {
  background: var(--gis-card);
}

.geo-table tbody tr:hover td.is-sticky {
  background: var(--gis-card-elevated);
}

.geo-table td.is-name {
  min-width: 136px;
  max-width: 220px;
  white-space: normal;
}

.geo-table td.is-num {
  text-align: right;
}

.geo-table td.is-mono {
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  color: var(--gis-text-secondary);
}

.geo-cell-code {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--gis-accent);
}

.geo-cell-name {
  display: block;
  overflow-wrap: anywhere;
  font-size: 12px;
  line-height: 1.5;
  color: var(--gis-text);
}

.geo-cell-lith {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  line-height: 1.55;
  color: var(--gis-text-secondary);
}

.geo-cell-empty {
  color: var(--gis-text-muted);
}

@media (max-width: 640px) {
  .geo-strata__hint {
    display: none;
  }
}
</style>
