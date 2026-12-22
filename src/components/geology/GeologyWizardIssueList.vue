<script setup lang="ts">
import { computed } from 'vue'
import { NAlert } from 'naive-ui'
import type { GeologyValidationIssue } from '@/types/geology'

/**
 * 质检错误 / 告警列表：
 * - 错误（error）阻断建模，使用 rose 语义色，并提供 data-validation-errors 容器；
 * - 告警（warning）不阻断，使用 amber 语义色，容器为 data-validation-warnings。
 * 每条 issue 展示 code / table / row / holeId / field / message。
 */
const props = defineProps<{
  issues: GeologyValidationIssue[]
  tone: 'error' | 'warning'
}>()

const isError = computed(() => props.tone === 'error')
const count = computed(() => props.issues.length)

const heading = computed(() =>
  isError.value
    ? `质检未通过 · ${count.value} 条阻断性错误`
    : `质检告警 · ${count.value} 条（不阻断流程）`,
)

const note = computed(() =>
  isError.value
    ? '以下错误会阻断建模：请修正源文件后重新质检，错误清零前无法进入「建模参数」。'
    : '告警仅供参考、不阻断建模：确认后可继续下一步；如涉及字段或配色建议，可在建模前或发布后调整。',
)
</script>

<template>
  <section
    v-if="issues.length > 0"
    class="geo-issues"
    :class="isError ? 'is-error' : 'is-warning'"
    :data-validation-errors="isError ? '' : undefined"
    :data-validation-warnings="isError ? undefined : ''"
    :aria-label="isError ? '质检错误列表' : '质检告警列表'"
  >
    <NAlert
      :type="isError ? 'error' : 'warning'"
      :bordered="false"
      :show-icon="true"
      class="geo-issues__alert"
      :data-issue-alert="tone"
    >
      <template #header>
        <span class="geo-issues__heading">{{ heading }}</span>
      </template>
      <div class="geo-issues__note">{{ note }}</div>
    </NAlert>

    <ul class="geo-issues__list">
      <li
        v-for="(issue, index) in issues"
        :key="`${tone}-${index}`"
        class="geo-issue"
        :data-validation-issue="tone"
        :data-issue-code="issue.code || 'issue'"
      >
        <div class="geo-issue__main">
          <span class="geo-issue__index" aria-hidden="true">{{ index + 1 }}</span>
          <code v-if="issue.code" class="geo-issue__code">{{ issue.code }}</code>
          <span class="geo-issue__message">{{ issue.message || '未提供问题描述' }}</span>
        </div>
        <dl class="geo-issue__meta">
          <div class="geo-issue__meta-item">
            <dt>表 table</dt>
            <dd :title="issue.table || '—'">{{ issue.table || '—' }}</dd>
          </div>
          <div class="geo-issue__meta-item">
            <dt>行 row</dt>
            <dd>{{ issue.row !== null && issue.row !== undefined ? issue.row : '—' }}</dd>
          </div>
          <div class="geo-issue__meta-item">
            <dt>钻孔 holeId</dt>
            <dd :title="issue.holeId || '—'">{{ issue.holeId || '—' }}</dd>
          </div>
          <div class="geo-issue__meta-item">
            <dt>字段 field</dt>
            <dd :title="issue.field || '—'">{{ issue.field || '—' }}</dd>
          </div>
        </dl>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.geo-issues {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.geo-issues__alert {
  border-radius: 10px;
  overflow-wrap: anywhere;
}

.geo-issues__heading {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.45;
}

.geo-issues__note {
  font-size: 11px;
  line-height: 1.65;
  opacity: 0.94;
  overflow-wrap: anywhere;
}

.geo-issues__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.geo-issue {
  min-width: 0;
  padding: 9px 11px;
  border-radius: 9px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.geo-issues.is-error .geo-issue {
  border-color: var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
}

.geo-issues.is-warning .geo-issue {
  border-color: var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
}

.geo-issue__main {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
  min-width: 0;
}

.geo-issue__index {
  flex: none;
  min-width: 14px;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.6;
  color: var(--gis-text-muted);
  font-variant-numeric: tabular-nums;
}

.geo-issue__code {
  flex: none;
  max-width: 100%;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.geo-issues.is-error .geo-issue__code {
  border-color: var(--gis-health-bad-border);
  color: var(--gis-health-bad-text);
}

.geo-issues.is-warning .geo-issue__code {
  border-color: var(--gis-health-warn-border);
  color: var(--gis-health-warn-text);
}

.geo-issue__message {
  flex: 1 1 180px;
  min-width: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--gis-text);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.geo-issue__meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 10px;
  margin: 7px 0 0;
  padding-top: 6px;
  border-top: 1px dashed var(--gis-border);
}

@media (min-width: 620px) {
  .geo-issue__meta {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

.geo-issue__meta-item {
  min-width: 0;
}

.geo-issue__meta-item dt {
  margin: 0;
  font-size: 9.5px;
  line-height: 1.5;
  letter-spacing: 0.02em;
  color: var(--gis-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.geo-issue__meta-item dd {
  margin: 0;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  line-height: 1.55;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
  word-break: break-word;
  font-variant-numeric: tabular-nums;
}
</style>
