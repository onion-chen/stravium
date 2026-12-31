<script setup lang="ts">
import { computed } from 'vue'
import { NIcon } from 'naive-ui'
import { CheckmarkOutline } from '@vicons/ionicons5'

/**
 * 钻孔上传与地质建模 4 步向导步骤条：
 * 自定义步骤条而非 NSteps，保证 390px 窄屏下 4 步不换行、不产生横向溢出；
 * 桌面端展示完整标题 + 描述，移动端收敛为短标题 + 紧凑标记。
 */
interface WizardStepDef {
  index: number
  title: string
  short: string
  description: string
}

const props = withDefaults(
  defineProps<{
    /** 当前步骤（1–4） */
    current: number
    /** 是否全部完成（提交成功） */
    allDone?: boolean
  }>(),
  { allDone: false },
)

const STEPS: WizardStepDef[] = [
  { index: 1, title: '数据源与坐标系', short: '数据源', description: '上传文件或选择数据集' },
  { index: 2, title: '质检结果', short: '质检', description: '错误、告警与地层摘要' },
  { index: 3, title: '建模参数', short: '参数', description: '插值、网格与配色方案' },
  { index: 4, title: '确认并提交', short: '确认', description: '核对摘要后提交任务' },
]

type StepState = 'done' | 'current' | 'upcoming'

function stateOf(index: number): StepState {
  if (props.allDone) return 'done'
  if (index < props.current) return 'done'
  if (index === props.current) return 'current'
  return 'upcoming'
}

const steps = computed(() =>
  STEPS.map((item) => ({
    ...item,
    state: stateOf(item.index),
  })),
)
</script>

<template>
  <nav class="geo-stepbar" aria-label="钻孔上传与地质建模步骤" data-wizard-steps>
    <ol class="geo-stepbar__list">
      <li
        v-for="item in steps"
        :key="item.index"
        class="geo-stepbar__item"
        :class="`is-${item.state}`"
        :data-step-index="item.index"
        :data-step-state="item.state"
        :aria-current="item.state === 'current' ? 'step' : undefined"
      >
        <span class="geo-stepbar__marker" aria-hidden="true">
          <NIcon v-if="item.state === 'done'" size="15"><CheckmarkOutline /></NIcon>
          <span v-else>{{ String(item.index).padStart(2, '0') }}</span>
        </span>
        <span class="geo-stepbar__text">
          <span class="geo-stepbar__title">
            <span class="geo-stepbar__title-full">{{ item.title }}</span>
            <span class="geo-stepbar__title-short">{{ item.short }}</span>
          </span>
          <span class="geo-stepbar__desc">{{ item.description }}</span>
        </span>
      </li>
    </ol>
  </nav>
</template>

<style scoped>
.geo-stepbar {
  width: 100%;
  min-width: 0;
}

.geo-stepbar__list {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.geo-stepbar__item {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  min-width: 0;
  padding: 2px 4px;
  text-align: center;
}

/* 步骤连接线：从当前列 marker 右侧连向下一列 marker 左侧 */
.geo-stepbar__item:not(:last-child)::after {
  content: '';
  position: absolute;
  top: 15px;
  left: calc(50% + 19px);
  width: calc(100% - 38px);
  height: 2px;
  border-radius: 2px;
  background: var(--gis-border);
  z-index: 0;
  transition: background-color 200ms ease;
}

.geo-stepbar__item.is-done:not(:last-child)::after {
  background: var(--gis-health-ok-border);
}

.geo-stepbar__item.is-current:not(:last-child)::after {
  background: linear-gradient(90deg, var(--gis-accent), var(--gis-border));
}

.geo-stepbar__marker {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex: none;
  border-radius: 999px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  transition: background-color 180ms ease, border-color 180ms ease, color 180ms ease,
    box-shadow 180ms ease;
}

.geo-stepbar__item.is-current .geo-stepbar__marker {
  border-color: var(--gis-accent);
  background: var(--gis-accent);
  color: #06121f;
  box-shadow: 0 0 0 4px var(--gis-accent-soft);
}

html.light .geo-stepbar__item.is-current .geo-stepbar__marker {
  color: #ffffff;
}

.geo-stepbar__item.is-done .geo-stepbar__marker {
  border-color: var(--gis-health-ok-border);
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
}

.geo-stepbar__text {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  min-width: 0;
  max-width: 100%;
}

.geo-stepbar__title {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  max-width: 100%;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--gis-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.geo-stepbar__item.is-current .geo-stepbar__title {
  color: var(--gis-text);
  font-weight: 600;
}

.geo-stepbar__item.is-done .geo-stepbar__title {
  color: var(--gis-text);
}

.geo-stepbar__title-short {
  display: none;
}

.geo-stepbar__desc {
  display: block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  line-height: 1.5;
  color: var(--gis-text-muted);
}

.geo-stepbar__item.is-current .geo-stepbar__desc {
  color: var(--gis-text-secondary);
}

@media (max-width: 640px) {
  .geo-stepbar__item {
    gap: 5px;
    padding: 2px 2px;
  }

  .geo-stepbar__item:not(:last-child)::after {
    top: 12px;
    left: calc(50% + 17px);
    width: calc(100% - 34px);
  }

  .geo-stepbar__marker {
    width: 24px;
    height: 24px;
    font-size: 9.5px;
  }

  .geo-stepbar__title-full {
    display: none;
  }

  .geo-stepbar__title-short {
    display: inline;
  }

  .geo-stepbar__title {
    font-size: 11px;
  }

  .geo-stepbar__desc {
    display: none;
  }
}
</style>
