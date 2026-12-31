<script setup lang="ts">
import { NButton, NIcon, NTag } from 'naive-ui'
import {
  CheckmarkCircleOutline,
  FolderOpenOutline,
  PlayOutline,
  RefreshOutline,
  TimeOutline,
} from '@vicons/ionicons5'
import StatusBadge from '@/components/StatusBadge.vue'

/**
 * 建模任务提交成功态：展示 jobId / jobType / datasetId / heavy / 当前状态，
 * 并给出「任务中心」「地质模型数据集」与「再建一个」三个后续动作。
 */
defineProps<{
  jobId: number
  datasetId: number
  datasetName: string
  jobType: string
  status: string
  queue: string
  heavy: boolean
  sourceMode: 'upload' | 'existing'
  fileName: string
}>()

const emit = defineEmits<{
  (e: 'go-jobs'): void
  (e: 'go-dataset'): void
  (e: 'restart'): void
}>()

const STATUS_TEXT: Record<string, string> = {
  pending: '等待中',
  running: '运行中',
  succeeded: '成功',
  failed: '失败',
  canceled: '已取消',
}

function statusLabel(status: string): string {
  return STATUS_TEXT[status] ?? status
}
</script>

<template>
  <div
    class="geo-success"
    data-wizard-success
    :data-success-job-id="jobId"
    :data-success-dataset-id="datasetId"
    :data-success-status="status"
    :data-success-queue="queue"
  >
    <div class="geo-success__card">
      <div class="geo-success__icon" aria-hidden="true">
        <NIcon size="34"><CheckmarkCircleOutline /></NIcon>
      </div>
      <div class="geo-success__kicker">提交成功</div>
      <h3 class="geo-success__title">建模任务已提交</h3>
      <p class="geo-success__desc">
        钻孔地质建模任务正在等待处理。完成后会生成三维地层模型（地层 GLB 和钻孔柱），届时可在「地质模型数据集」中发布地质模型图层。
      </p>

      <dl class="geo-success__meta">
        <div class="geo-success__row">
          <dt class="geo-success__k">任务编号</dt>
          <dd class="geo-success__v">
            <span class="font-mono-code text-sm font-semibold text-cyan-300" data-success-job-id-text>
              #{{ jobId }}
            </span>
          </dd>
        </div>
        <div class="geo-success__row">
          <dt class="geo-success__k">任务类型</dt>
          <dd class="geo-success__v">钻孔地质建模</dd>
        </div>
        <div class="geo-success__row">
          <dt class="geo-success__k">目标数据集</dt>
          <dd class="geo-success__v">
            <code class="geo-success__inline-code">#{{ datasetId }}</code>
            <span class="break-all">{{ datasetName || '地质数据集' }}</span>
          </dd>
        </div>
        <div class="geo-success__row">
          <dt class="geo-success__k">处理方式</dt>
          <dd class="geo-success__v">
            <NTag size="tiny" :bordered="false" :type="heavy ? 'warning' : 'info'" round>
              {{ heavy ? '后台处理' : '轻量处理' }}
            </NTag>
            <span class="text-[11px] text-slate-500">
              {{ heavy ? '可能需要几分钟，请耐心等待' : '通常很快完成' }}
            </span>
          </dd>
        </div>
        <div class="geo-success__row">
          <dt class="geo-success__k">当前状态</dt>
          <dd class="geo-success__v">
            <StatusBadge kind="jobStatus" :value="status || 'pending'" />
            <code class="font-mono-code text-[11px] text-slate-400">{{ statusLabel(status || 'pending') }}</code>
          </dd>
        </div>
        <div class="geo-success__row">
          <dt class="geo-success__k">数据来源</dt>
          <dd class="geo-success__v text-[11.5px] leading-relaxed">
            <template v-if="sourceMode === 'upload'">
              上传钻孔文件 <span class="break-all font-medium text-slate-200">{{ fileName || '—' }}</span>
              （已自动创建数据集，并提交钻孔数据检查任务）
            </template>
            <template v-else>已有地质数据集（直接提交建模任务，未重复上传文件）</template>
          </dd>
        </div>
      </dl>

      <div class="geo-success__actions">
        <NButton type="primary" data-success-action="jobs" @click="emit('go-jobs')">
          <template #icon><NIcon><PlayOutline /></NIcon></template>
          查看任务进度
        </NButton>
        <NButton secondary data-success-action="dataset" @click="emit('go-dataset')">
          <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
          查看地质数据集
        </NButton>
        <NButton secondary data-success-action="restart" @click="emit('restart')">
          <template #icon><NIcon><RefreshOutline /></NIcon></template>
          再建一个
        </NButton>
      </div>

      <div class="geo-success__guide">
        <div class="flex items-start gap-1.5">
          <NIcon class="mt-0.5 shrink-0 text-slate-500"><TimeOutline /></NIcon>
          <span>
            任务编号 <code>#{{ jobId }}</code> · 数据集编号 <code>#{{ datasetId }}</code>
          </span>
        </div>
        <div class="mt-1.5">
          「查看任务进度」会按当前数据集筛选本次任务；「查看地质数据集」会打开目标数据集，状态变为「就绪」后可发布图层；「再建一个」会清空当前文件、质检结果和参数，并重新加载配色方案与数据集列表。
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.geo-success {
  padding-top: 4px;
}

.geo-success__card {
  margin: 0 auto;
  max-width: 620px;
  padding: 22px 18px 18px;
  border-radius: 14px;
  border: 1px solid var(--gis-health-ok-border);
  background: var(--gis-health-ok-bg);
  text-align: center;
}

.geo-success__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 58px;
  height: 58px;
  border-radius: 999px;
  border: 1px solid var(--gis-health-ok-border);
  background: var(--gis-card);
  color: var(--gis-health-ok-text);
}

.geo-success__kicker {
  margin-top: 9px;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: 0.16em;
  color: var(--gis-health-ok-text);
}

.geo-success__title {
  margin: 5px 0 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--gis-text);
}

.geo-success__desc {
  margin: 7px auto 0;
  max-width: 52ch;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-success__desc strong {
  color: var(--gis-health-warn-text);
  font-weight: 600;
}

.geo-success__desc code,
.geo-success__inline-code {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

.geo-success__meta {
  margin: 14px 0 0;
  padding: 11px 12px;
  border-radius: 11px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  text-align: left;
}

.geo-success__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 12px;
  padding: 6px 0;
}

.geo-success__row + .geo-success__row {
  border-top: 1px dashed var(--gis-border);
}

.geo-success__k {
  flex: none;
  margin: 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--gis-text-muted);
}

.geo-success__v {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 4px 6px;
  min-width: 0;
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--gis-text);
  text-align: right;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.geo-success__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 14px;
}

.geo-success__guide {
  margin-top: 13px;
  padding-top: 11px;
  border-top: 1px dashed var(--gis-border);
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--gis-text-muted);
  text-align: left;
  overflow-wrap: anywhere;
}

.geo-success__guide code {
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

@media (max-width: 520px) {
  .geo-success__card {
    padding: 16px 11px 13px;
  }

  .geo-success__k {
    flex: 1 1 100%;
  }

  .geo-success__v {
    justify-content: flex-start;
    text-align: left;
    flex: 1 1 100%;
  }
}
</style>
