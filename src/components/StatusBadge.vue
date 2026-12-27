<script setup lang="ts">
import { computed } from 'vue'
import { NTag } from 'naive-ui'
import type {
  AssetCategory,
  DatasetStatus,
  JobQueue,
  JobStatus,
  LayerVisibility,
  ServiceType,
} from '@/types/domain'
import { formatServiceVersionLabel } from '@/utils/gisMeta'

type BadgeKind =
  | 'datasetStatus'
  | 'category'
  | 'serviceType'
  | 'jobStatus'
  | 'jobQueue'
  | 'visibility'
  | 'enabled'

const props = defineProps<{
  kind: BadgeKind
  value:
    | DatasetStatus
    | AssetCategory
    | ServiceType
    | JobStatus
    | JobQueue
    | LayerVisibility
    | boolean
    | string
  /** 仅 kind="serviceType" 时使用：展示为 WMS 1.3.0 / WFS 2.0.0 等版本标签 */
  serviceVersion?: string | null
}>()

const config = computed<{
  label: string
  type: 'default' | 'primary' | 'info' | 'success' | 'warning' | 'error'
}>(() => {
  const val = props.value
  switch (props.kind) {
    case 'datasetStatus':
      if (val === 'ready') return { label: '就绪', type: 'success' }
      if (val === 'processing') return { label: '处理中', type: 'info' }
      if (val === 'failed') return { label: '失败', type: 'error' }
      return { label: String(val), type: 'default' }

    case 'category':
      if (val === 'vector') return { label: '矢量', type: 'primary' }
      if (val === 'imagery') return { label: '栅格数据', type: 'warning' }
      if (val === 'terrain') return { label: '地形数据', type: 'success' }
      if (val === 'model_3d') return { label: '三维模型', type: 'info' }
      if (val === 'gravity_field') return { label: '重力数据', type: 'warning' }
      if (val === 'geology') return { label: '地质模型', type: 'info' }
      return { label: String(val), type: 'default' }

    case 'serviceType':
      if (
        val === 'wms_wmts' ||
        val === 'wfs' ||
        val === 'mvt' ||
        val === 'terrain' ||
        val === '3dtiles' ||
        val === 'three_model' ||
        val === 'gravity_field' ||
        val === 'geology_model'
      ) {
        return {
          label: formatServiceVersionLabel(val, props.serviceVersion),
          type:
            val === 'wms_wmts'
              ? 'primary'
              : val === 'wfs'
                ? 'info'
                : val === 'mvt'
                  ? 'info'
                  : val === 'terrain'
                    ? 'success'
                    : val === 'three_model'
                      ? 'info'
                      : val === 'geology_model'
                        ? 'info'
                        : 'warning',
        }
      }
      return { label: String(val), type: 'default' }

    case 'jobStatus':
      if (val === 'pending') return { label: '等待中', type: 'default' }
      if (val === 'running') return { label: '运行中', type: 'info' }
      if (val === 'succeeded') return { label: '成功', type: 'success' }
      if (val === 'failed') return { label: '失败', type: 'error' }
      if (val === 'canceled') return { label: '已取消', type: 'warning' }
      return { label: String(val), type: 'default' }

    case 'jobQueue':
      if (val === 'light') return { label: 'light', type: 'info' }
      if (val === 'heavy') return { label: 'heavy', type: 'warning' }
      return { label: String(val), type: 'default' }

    case 'visibility':
      if (val === 'public') return { label: '公开', type: 'success' }
      if (val === 'private') return { label: '私有', type: 'default' }
      return { label: String(val), type: 'default' }

    case 'enabled':
      return val ? { label: '启用', type: 'success' } : { label: '停用', type: 'default' }

    default:
      return { label: String(val), type: 'default' }
  }
})
</script>

<template>
  <NTag :type="config.type" size="small" :bordered="false" round>
    {{ config.label }}
  </NTag>
</template>
