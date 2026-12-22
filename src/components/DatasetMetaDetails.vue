<script setup lang="ts">
import { computed } from 'vue'
import type { AssetCategory } from '@/types/domain'
import { formatBytes } from '@/utils/format'
import {
  formatMetaCount,
  formatMetaRawNumber,
  parseGeologyMeta,
  parseGravityFieldMeta,
  parseMetaJson,
  parseModel3dMeta,
  type GeologyMeta,
  type GravityFieldMeta,
  type Model3dMeta,
  type ThreeModelMeta,
  type TilesModelMeta,
} from '@/utils/datasetMeta'

/**
 * 详情抽屉里的「扩展元数据摘要」：仅 model_3d / gravity_field / geology 显示。
 * - model_3d：按 metaJson 内容自适应展示「3D Tiles 打包元数据」或「单体模型统计 / 动画」；
 *   判定不依赖已移除的 three_model 类别（见 parseModel3dMeta）。
 * - gravity_field：展示重力数据（物理量 / 网格 / 历元 / 时间范围）。
 * - geology：展示钻孔地质模型（钻孔数 / 地层数 / 插值算法 / 网格分辨率 / 缓冲比例 /
 *   配色方案 / 警告 / 地理锚点 / 高程范围 / 模型产物路径），见 parseGeologyMeta。
 * - 基本信息与技术元数据（rawKey / artifactKey / tableName / metaJson）仍由 DatasetsView 维护；
 * - 这里只读取 dataset.metaJson，做容错解析后以紧凑指标卡展示；
 * - 缺失字段显示 `—`，非法 JSON / 空 metaJson 不抛异常并给出说明。
 */
const props = defineProps<{
  category: AssetCategory
  metaJson?: string | null
}>()

const isModel3d = computed(() => props.category === 'model_3d')
const isGravityField = computed(() => props.category === 'gravity_field')
const isGeology = computed(() => props.category === 'geology')
const visible = computed(() => isModel3d.value || isGravityField.value || isGeology.value)

const sectionClass = computed(() => {
  if (isGravityField.value) return 'meta-extra--gravity'
  if (isGeology.value) return 'meta-extra--geology'
  return 'meta-extra--three'
})

const parsedRecord = computed(() => parseMetaJson(props.metaJson))
const modelMeta = computed<Model3dMeta>(() => parseModel3dMeta(props.metaJson))
const threeMeta = computed<ThreeModelMeta | null>(() =>
  isModel3d.value ? modelMeta.value.single : null,
)
const tilesMeta = computed<TilesModelMeta | null>(() =>
  isModel3d.value ? modelMeta.value.tiles : null,
)
const gravityMeta = computed<GravityFieldMeta | null>(() =>
  isGravityField.value ? parseGravityFieldMeta(props.metaJson) : null,
)
const geologyMeta = computed<GeologyMeta | null>(() =>
  isGeology.value ? parseGeologyMeta(props.metaJson) : null,
)

/** 单体模型 / 3D Tiles：仅 model_3d 类别，按 metaJson 信号自适应（不依赖旧 three_model 类别）。 */
const isSingleModel = computed(() => isModel3d.value && modelMeta.value.kind === 'single_model')
const isTiles = computed(() => isModel3d.value && modelMeta.value.kind === 'tiles')
const modelKindAttr = computed(() => {
  if (!isModel3d.value) return undefined
  if (isTiles.value) return 'tiles'
  if (isSingleModel.value) return 'single_model'
  return 'unknown'
})

const metaInvalid = computed(() => {
  const raw = props.metaJson
  if (raw === null || raw === undefined) return false
  if (typeof raw === 'string' && !raw.trim()) return false
  return parsedRecord.value === null
})

const hasAny = computed(() => {
  if (isSingleModel.value) return Boolean(threeMeta.value?.hasAny)
  if (isTiles.value) return Boolean(tilesMeta.value?.hasAny)
  if (isGravityField.value) return Boolean(gravityMeta.value?.hasAny)
  if (isGeology.value) return Boolean(geologyMeta.value?.hasAny)
  return false
})

const metaState = computed(() => {
  if (isModel3d.value) {
    if (modelMeta.value.kind === 'invalid') return 'invalid'
    return hasAny.value ? 'ok' : 'empty'
  }
  if (metaInvalid.value) return 'invalid'
  return hasAny.value ? 'ok' : 'empty'
})

const emptyNote = computed(() => {
  if (isModel3d.value) {
    if (metaInvalid.value) {
      return 'metaJson 为空或不是合法 JSON，暂无法识别 3D Tiles 或单体模型元数据。'
    }
    if (isSingleModel.value) return 'metaJson 中暂未提供以下扩展字段，显示为 —。'
    return 'metaJson 中暂未识别到 3D Tiles 或单体模型扩展字段，待处理完成后可查看 3D Tiles / 单体模型元数据。'
  }
  if (isGeology.value) {
    if (metaInvalid.value) {
      return 'metaJson 为空或不是合法 JSON，暂无法识别地质模型元数据，以下扩展字段暂显示为 —。'
    }
    return 'metaJson 中暂未识别到地质模型扩展字段；完成钻孔建模后可查看钻孔数、地层数、插值算法等元数据。'
  }
  if (metaInvalid.value) return 'metaJson 为空或不是合法 JSON，以下扩展字段暂显示为 —。'
  return 'metaJson 中暂未提供以下扩展字段，显示为 —。'
})

const headingTitle = computed(() => {
  if (isGeology.value) return '地质模型元数据'
  if (isGravityField.value) return '重力数据元数据'
  if (isTiles.value) return '3D Tiles 元数据'
  if (isSingleModel.value) return '单体模型元数据'
  return '模型元数据'
})

const headingTag = computed(() => {
  if (isGeology.value) return 'GEOLOGY_MODEL'
  if (isGravityField.value) return 'GRAVITY_FIELD'
  if (isTiles.value) return '3D_TILES'
  if (isSingleModel.value) return 'SINGLE_MODEL'
  return 'MODEL_3D'
})

const animationNames = computed(() => threeMeta.value?.animationNames ?? [])
const visibleAnimationNames = computed(() => animationNames.value.slice(0, 8))
const extraAnimationCount = computed(() => Math.max(0, animationNames.value.length - 8))

const fileFormats = computed(() => tilesMeta.value?.fileFormats ?? [])
const tileWarnings = computed(() => tilesMeta.value?.warnings ?? [])
const visibleTileWarnings = computed(() => tileWarnings.value.slice(0, 3))
const extraTileWarningCount = computed(() => Math.max(0, tileWarnings.value.length - 3))

const epochs = computed(() => gravityMeta.value?.epochs ?? [])
const visibleEpochs = computed(() => epochs.value.slice(0, 6))
const extraEpochCount = computed(() => Math.max(0, epochs.value.length - 6))

const geologyWarnings = computed(() => geologyMeta.value?.warnings ?? [])
const visibleGeologyWarnings = computed(() => geologyWarnings.value.slice(0, 3))
const extraGeologyWarningCount = computed(() => Math.max(0, geologyWarnings.value.length - 3))

const geologyArtifactText = computed(() => {
  const meta = geologyMeta.value
  if (!meta) return '—'
  return meta.artifactKey ?? meta.manifestKey ?? meta.manifestFile ?? meta.modelGlb ?? '—'
})

const geologyArtifactFiles = computed(() => {
  const meta = geologyMeta.value
  if (!meta) return []
  const main = geologyArtifactText.value
  const files: Array<{ key: string; value: string }> = []
  const manifest = meta.manifestKey ?? meta.manifestFile
  if (manifest) files.push({ key: 'manifest', value: manifest })
  if (meta.modelGlb) files.push({ key: 'model', value: meta.modelGlb })
  if (meta.boreholesFile) files.push({ key: 'boreholes', value: meta.boreholesFile })
  if (meta.surfacesFile) files.push({ key: 'surfaces', value: meta.surfacesFile })
  return files.filter((file) => file.value !== main)
})

const geologyArtifactSummary = computed(() => {
  const meta = geologyMeta.value
  if (!meta) return ''
  const parts: string[] = []
  if (meta.fileCount !== null) parts.push(`${formatMetaCount(meta.fileCount)} 个文件`)
  if (meta.totalBytes !== null) parts.push(formatBytes(meta.totalBytes))
  return parts.join(' · ')
})

function rawNumber(value: number | null | undefined): string {
  return value === null || value === undefined ? '' : String(value)
}

function bboxRaw(meta: ThreeModelMeta | null): string {
  if (!meta?.bbox) return ''
  return [...meta.bbox.min, ...meta.bbox.max].join(',')
}

function gridRaw(meta: GravityFieldMeta | null): string {
  if (!meta) return ''
  if (meta.gridWidth === null && meta.gridHeight === null) return ''
  return `${meta.gridWidth ?? ''}x${meta.gridHeight ?? ''}`
}

function rangeRaw(meta: GravityFieldMeta | null): string {
  if (!meta) return ''
  if (!meta.timeRangeStart && !meta.timeRangeEnd) return ''
  return `${meta.timeRangeStart ?? ''}|${meta.timeRangeEnd ?? ''}`
}

function geologyOriginRaw(meta: GeologyMeta | null): string {
  if (!meta?.origin) return ''
  return `${meta.origin.lng},${meta.origin.lat}${meta.origin.alt !== null ? `,${meta.origin.alt}` : ''}`
}

function geologyElevationRaw(meta: GeologyMeta | null): string {
  if (!meta?.elevationRange) return ''
  return `${meta.elevationRange.min ?? ''}|${meta.elevationRange.max ?? ''}`
}

function geologySchemeRaw(meta: GeologyMeta | null): string {
  if (!meta) return ''
  if (meta.schemeId === null && meta.schemeName === null) return ''
  return `${meta.schemeId ?? ''}|${meta.schemeName ?? ''}`
}

function formatTilesError(value: number | null): string {
  return value === null ? '—' : formatMetaRawNumber(value)
}

function formatTilesBytes(value: number | null): string {
  return value === null ? '—' : formatBytes(value)
}

function formatOptionalText(value: string | null): string {
  return value ?? '—'
}
</script>

<template>
  <section
    v-if="visible"
    class="meta-extra"
    :class="sectionClass"
    :data-meta-extra="category"
    :data-meta-state="metaState"
    :data-meta-model-kind="modelKindAttr"
  >
    <div class="meta-extra__head">
      <div class="meta-extra__heading">
        <span class="meta-extra__bar" aria-hidden="true" />
        <span class="meta-extra__title">{{ headingTitle }}</span>
        <span class="meta-extra__tag">{{ headingTag }}</span>
      </div>
      <span class="meta-extra__source">来自 metaJson 扩展字段</span>
    </div>

    <p v-if="!hasAny" class="meta-extra__empty" data-meta-empty>
      {{ emptyNote }}
    </p>

    <!-- 单体模型（ingest_three_model / convert_model_3d 单模型）：包围盒 / 顶点数 / 三角面数 / 动画数 + 网格数 / 材质数 / 动画名 -->
    <div v-if="isSingleModel && threeMeta" class="meta-grid" data-meta-grid="three_model">
      <div
        class="meta-cell meta-cell--wide"
        data-meta-field="bbox"
        :data-meta-raw="bboxRaw(threeMeta)"
        :data-meta-missing="threeMeta.bbox ? 'false' : 'true'"
      >
        <span class="meta-cell__label">
          包围盒
          <code class="meta-cell__key">bbox</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': !threeMeta.bbox }"
          :title="threeMeta.bbox ? threeMeta.bboxText : '未提供'"
        >
          {{ threeMeta.bboxText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="vertexCount"
        :data-meta-raw="rawNumber(threeMeta.vertexCount)"
        :data-meta-missing="threeMeta.vertexCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          顶点数
          <code class="meta-cell__key">vertexCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': threeMeta.vertexCount === null }"
          :title="threeMeta.vertexCount === null ? '未提供' : String(threeMeta.vertexCount)"
        >
          {{ formatMetaCount(threeMeta.vertexCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="triangleCount"
        :data-meta-raw="rawNumber(threeMeta.triangleCount)"
        :data-meta-missing="threeMeta.triangleCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          三角面数
          <code class="meta-cell__key">triangleCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': threeMeta.triangleCount === null }"
          :title="threeMeta.triangleCount === null ? '未提供' : String(threeMeta.triangleCount)"
        >
          {{ formatMetaCount(threeMeta.triangleCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="animationCount"
        :data-meta-raw="rawNumber(threeMeta.animationCount)"
        :data-meta-missing="threeMeta.animationCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          动画数
          <code class="meta-cell__key">animationCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': threeMeta.animationCount === null }"
          :title="threeMeta.animationCount === null ? '未提供' : String(threeMeta.animationCount)"
        >
          {{ formatMetaCount(threeMeta.animationCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="meshCount"
        :data-meta-raw="rawNumber(threeMeta.meshCount)"
        :data-meta-missing="threeMeta.meshCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          网格数
          <code class="meta-cell__key">meshCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': threeMeta.meshCount === null }"
          :title="threeMeta.meshCount === null ? '未提供' : String(threeMeta.meshCount)"
        >
          {{ formatMetaCount(threeMeta.meshCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="materialCount"
        :data-meta-raw="rawNumber(threeMeta.materialCount)"
        :data-meta-missing="threeMeta.materialCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          材质数
          <code class="meta-cell__key">materialCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': threeMeta.materialCount === null }"
          :title="threeMeta.materialCount === null ? '未提供' : String(threeMeta.materialCount)"
        >
          {{ formatMetaCount(threeMeta.materialCount) }}
        </span>
      </div>

      <div
        v-if="animationNames.length > 0"
        class="meta-cell meta-cell--wide"
        data-meta-field="animationNames"
        :data-meta-raw="animationNames.join('|')"
      >
        <span class="meta-cell__label">
          动画列表
          <code class="meta-cell__key">animations</code>
          <span class="meta-cell__count">{{ animationNames.length }} 个</span>
        </span>
        <span class="meta-list">
          <span
            v-for="(name, index) in visibleAnimationNames"
            :key="`${index}-${name}`"
            class="meta-chip"
            data-animation-name
          >
            {{ name }}
          </span>
          <span v-if="extraAnimationCount > 0" class="meta-chip meta-chip--more">
            +{{ extraAnimationCount }}
          </span>
        </span>
      </div>
    </div>

    <!-- 3D Tiles（package_3dtiles / extrude_3dtiles / convert_model_3d→3dtiles / probe）：瓦片数 / 文件数 / 模型文件数 / 文件格式 / 几何误差 / 资源版本 / 打包模式 / 总大小 / 瓦片集键 -->
    <div v-if="isTiles && tilesMeta" class="meta-grid" data-meta-grid="model_3d_tiles">
      <div
        class="meta-cell"
        data-meta-field="tileCount"
        :data-meta-raw="rawNumber(tilesMeta.tileCount)"
        :data-meta-missing="tilesMeta.tileCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          瓦片数
          <code class="meta-cell__key">tileCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': tilesMeta.tileCount === null }"
          :title="tilesMeta.tileCount === null ? '未提供' : String(tilesMeta.tileCount)"
        >
          {{ formatMetaCount(tilesMeta.tileCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="fileCount"
        :data-meta-raw="rawNumber(tilesMeta.fileCount)"
        :data-meta-missing="tilesMeta.fileCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          文件数
          <code class="meta-cell__key">fileCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': tilesMeta.fileCount === null }"
          :title="tilesMeta.fileCount === null ? '未提供' : String(tilesMeta.fileCount)"
        >
          {{ formatMetaCount(tilesMeta.fileCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="modelFileCount"
        :data-meta-raw="rawNumber(tilesMeta.modelFileCount)"
        :data-meta-missing="tilesMeta.modelFileCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          模型文件数
          <code class="meta-cell__key">modelFileCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': tilesMeta.modelFileCount === null }"
          :title="tilesMeta.modelFileCount === null ? '未提供' : String(tilesMeta.modelFileCount)"
        >
          {{ formatMetaCount(tilesMeta.modelFileCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="totalBytes"
        :data-meta-raw="rawNumber(tilesMeta.totalBytes)"
        :data-meta-missing="tilesMeta.totalBytes === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          总大小
          <code class="meta-cell__key">totalBytes</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': tilesMeta.totalBytes === null }"
          :title="tilesMeta.totalBytes === null ? '未提供' : String(tilesMeta.totalBytes)"
        >
          {{ formatTilesBytes(tilesMeta.totalBytes) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="geometricError"
        :data-meta-raw="rawNumber(tilesMeta.geometricError)"
        :data-meta-missing="tilesMeta.geometricError === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          几何误差
          <code class="meta-cell__key">geometricError</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': tilesMeta.geometricError === null }"
          :title="tilesMeta.geometricError === null ? '未提供' : String(tilesMeta.geometricError)"
        >
          {{ formatTilesError(tilesMeta.geometricError) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="assetVersion"
        :data-meta-raw="tilesMeta.assetVersion ?? ''"
        :data-meta-missing="tilesMeta.assetVersion === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          资源版本
          <code class="meta-cell__key">assetVersion</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': tilesMeta.assetVersion === null }"
          :title="tilesMeta.assetVersion ?? '未提供'"
        >
          {{ formatOptionalText(tilesMeta.assetVersion) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="packagingMode"
        :data-meta-raw="tilesMeta.packagingMode ?? ''"
        :data-meta-missing="tilesMeta.packagingMode === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          打包模式
          <code class="meta-cell__key">packagingMode</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': tilesMeta.packagingMode === null }"
          :title="tilesMeta.packagingMode ?? '未提供'"
        >
          {{ formatOptionalText(tilesMeta.packagingMode) }}
        </span>
      </div>

      <div
        class="meta-cell meta-cell--wide"
        data-meta-field="fileFormats"
        :data-meta-raw="fileFormats.join('|')"
        :data-meta-missing="fileFormats.length === 0 ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          文件格式
          <code class="meta-cell__key">fileFormats</code>
          <span v-if="fileFormats.length > 0" class="meta-cell__count">{{ fileFormats.length }} 种</span>
        </span>
        <span v-if="fileFormats.length > 0" class="meta-list">
          <span
            v-for="(format, index) in fileFormats"
            :key="`${index}-${format}`"
            class="meta-chip"
            data-file-format
          >
            {{ format }}
          </span>
        </span>
        <span v-else class="meta-cell__value is-missing">—</span>
      </div>

      <div
        class="meta-cell meta-cell--wide"
        data-meta-field="tilesetKey"
        :data-meta-raw="tilesMeta.tilesetKey ?? ''"
        :data-meta-missing="tilesMeta.tilesetKey === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          瓦片集键
          <code class="meta-cell__key">tilesetKey</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': tilesMeta.tilesetKey === null }"
          :title="tilesMeta.tilesetKey ?? '未提供'"
        >
          {{ formatOptionalText(tilesMeta.tilesetKey) }}
        </span>
      </div>

      <div
        v-if="tilesMeta.boundingMethod !== null"
        class="meta-cell"
        data-meta-field="boundingMethod"
        :data-meta-raw="tilesMeta.boundingMethod"
      >
        <span class="meta-cell__label">
          定位方式
          <code class="meta-cell__key">boundingMethod</code>
        </span>
        <span class="meta-cell__value font-mono-code" :title="tilesMeta.boundingMethod">
          {{ tilesMeta.boundingMethod }}
        </span>
      </div>

      <div
        v-if="tilesMeta.featureCount !== null"
        class="meta-cell"
        data-meta-field="featureCount"
        :data-meta-raw="rawNumber(tilesMeta.featureCount)"
      >
        <span class="meta-cell__label">
          要素数
          <code class="meta-cell__key">featureCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :title="String(tilesMeta.featureCount)"
        >
          {{ formatMetaCount(tilesMeta.featureCount) }}
        </span>
      </div>

      <div
        v-if="tilesMeta.generator !== null"
        class="meta-cell"
        data-meta-field="generator"
        :data-meta-raw="tilesMeta.generator"
      >
        <span class="meta-cell__label">
          生成方式
          <code class="meta-cell__key">generator</code>
        </span>
        <span class="meta-cell__value font-mono-code" :title="tilesMeta.generator">
          {{ tilesMeta.generator }}
        </span>
      </div>

      <div
        v-if="tileWarnings.length > 0"
        class="meta-cell meta-cell--wide"
        data-meta-field="warnings"
        :data-meta-raw="tileWarnings.join('|')"
      >
        <span class="meta-cell__label">
          警告
          <code class="meta-cell__key">warnings</code>
          <span class="meta-cell__count">{{ tileWarnings.length }} 条</span>
        </span>
        <span class="meta-list">
          <span
            v-for="(warning, index) in visibleTileWarnings"
            :key="`${index}-${warning}`"
            class="meta-chip meta-chip--warn"
            data-tile-warning
          >
            {{ warning }}
          </span>
          <span v-if="extraTileWarningCount > 0" class="meta-chip meta-chip--more">
            +{{ extraTileWarningCount }}
          </span>
        </span>
      </div>
    </div>

    <!-- gravity_field（重力数据）：物理量 / 单位 / 网格尺寸 / 是否时变 / 历元数 / 时间范围 + 历元标签 -->
    <div v-if="isGravityField && gravityMeta" class="meta-grid" data-meta-grid="gravity_field">
      <div
        class="meta-cell"
        data-meta-field="quantity"
        :data-meta-raw="gravityMeta.quantity ?? ''"
        :data-meta-missing="gravityMeta.quantity === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          物理量
          <code class="meta-cell__key">quantity</code>
        </span>
        <span
          class="meta-cell__value"
          :class="{ 'is-missing': gravityMeta.quantity === null }"
          :title="gravityMeta.quantity ?? '未提供'"
        >
          {{ gravityMeta.quantity ?? '—' }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="unit"
        :data-meta-raw="gravityMeta.unit ?? ''"
        :data-meta-missing="gravityMeta.unit === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          单位
          <code class="meta-cell__key">unit</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': gravityMeta.unit === null }"
          :title="gravityMeta.unit ?? '未提供'"
        >
          {{ gravityMeta.unit ?? '—' }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="grid"
        :data-meta-raw="gridRaw(gravityMeta)"
        :data-meta-missing="gravityMeta.gridWidth === null && gravityMeta.gridHeight === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          网格尺寸
          <code class="meta-cell__key">width × height</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': gravityMeta.gridWidth === null && gravityMeta.gridHeight === null }"
          :title="gravityMeta.gridText === '—' ? '未提供' : gravityMeta.gridText"
        >
          {{ gravityMeta.gridText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="timeVarying"
        :data-meta-raw="gravityMeta.timeVarying === null ? '' : String(gravityMeta.timeVarying)"
        :data-meta-missing="gravityMeta.timeVarying === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          是否时变
          <code class="meta-cell__key">timeVarying</code>
        </span>
        <span
          class="meta-cell__value"
          :class="{
            'is-missing': gravityMeta.timeVarying === null,
            'meta-value--on': gravityMeta.timeVarying === true,
          }"
          :title="gravityMeta.timeVarying === null ? '未提供' : gravityMeta.timeVaryingText"
        >
          {{ gravityMeta.timeVaryingText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="epochCount"
        :data-meta-raw="rawNumber(gravityMeta.epochCount)"
        :data-meta-missing="gravityMeta.epochCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          历元数
          <code class="meta-cell__key">epochCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': gravityMeta.epochCount === null }"
          :title="gravityMeta.epochCount === null ? '未提供' : String(gravityMeta.epochCount)"
        >
          {{ formatMetaCount(gravityMeta.epochCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="timeRange"
        :data-meta-raw="rangeRaw(gravityMeta)"
        :data-meta-missing="gravityMeta.timeRangeText === '—' ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          时间范围
          <code class="meta-cell__key">timeRange</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{
            'is-missing': gravityMeta.timeRangeText === '—',
            'meta-value--on': gravityMeta.timeVarying === true,
          }"
          :title="gravityMeta.timeRangeText === '—' ? '未提供' : gravityMeta.timeRangeText"
        >
          {{ gravityMeta.timeRangeText }}
        </span>
      </div>

      <div
        v-if="epochs.length > 0"
        class="meta-cell meta-cell--wide"
        data-meta-field="epochs"
        :data-meta-raw="epochs.join('|')"
      >
        <span class="meta-cell__label">
          历元标签
          <code class="meta-cell__key">epochs</code>
          <span class="meta-cell__count">{{ epochs.length }} 个</span>
        </span>
        <span class="meta-list">
          <span
            v-for="(label, index) in visibleEpochs"
            :key="`${index}-${label}`"
            class="meta-chip"
            data-epoch-label
          >
            {{ label }}
          </span>
          <span v-if="extraEpochCount > 0" class="meta-chip meta-chip--more">
            +{{ extraEpochCount }}
          </span>
        </span>
      </div>
    </div>

    <!-- geology（钻孔地质模型）：钻孔数 / 地层数 / 插值算法 / 网格分辨率 / 缓冲比例 / 配色方案 / 警告 / 地理锚点 / 高程范围 / 模型产物 -->
    <div v-if="isGeology && geologyMeta" class="meta-grid" data-meta-grid="geology">
      <div
        class="meta-cell"
        data-meta-field="boreholeCount"
        data-geology-meta="borehole-count"
        :data-geology-meta-borehole-count="rawNumber(geologyMeta.boreholeCount)"
        :data-meta-raw="rawNumber(geologyMeta.boreholeCount)"
        :data-meta-missing="geologyMeta.boreholeCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          钻孔数
          <code class="meta-cell__key">boreholeCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': geologyMeta.boreholeCount === null }"
          :title="geologyMeta.boreholeCount === null ? '未提供' : String(geologyMeta.boreholeCount)"
        >
          {{ formatMetaCount(geologyMeta.boreholeCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="strataCount"
        data-geology-meta="strata-count"
        :data-geology-meta-strata-count="rawNumber(geologyMeta.strataCount)"
        :data-meta-raw="rawNumber(geologyMeta.strataCount)"
        :data-meta-missing="geologyMeta.strataCount === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          地层数
          <code class="meta-cell__key">strataCount</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': geologyMeta.strataCount === null }"
          :title="geologyMeta.strataCount === null ? '未提供' : String(geologyMeta.strataCount)"
        >
          {{ formatMetaCount(geologyMeta.strataCount) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="interpolation"
        data-geology-meta="interpolation"
        :data-geology-meta-interpolation="geologyMeta.interpolation ?? ''"
        :data-meta-raw="geologyMeta.interpolation ?? ''"
        :data-meta-missing="geologyMeta.interpolation === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          插值算法
          <code class="meta-cell__key">interpolation</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': geologyMeta.interpolation === null }"
          :title="geologyMeta.interpolation ?? '未提供'"
        >
          {{ geologyMeta.interpolation ?? '—' }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="gridSize"
        data-geology-meta="grid-size"
        :data-geology-meta-grid-size="rawNumber(geologyMeta.gridSize)"
        :data-meta-raw="rawNumber(geologyMeta.gridSize)"
        :data-meta-missing="geologyMeta.gridSize === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          网格分辨率
          <code class="meta-cell__key">gridSize</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': geologyMeta.gridSize === null }"
          :title="geologyMeta.gridSize === null ? '未提供' : `gridSize = ${geologyMeta.gridSize}`"
        >
          {{ geologyMeta.gridText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="bufferRatio"
        data-geology-meta="buffer-ratio"
        :data-geology-meta-buffer-ratio="rawNumber(geologyMeta.bufferRatio)"
        :data-meta-raw="rawNumber(geologyMeta.bufferRatio)"
        :data-meta-missing="geologyMeta.bufferRatio === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          缓冲比例
          <code class="meta-cell__key">bufferRatio</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': geologyMeta.bufferRatio === null }"
          :title="
            geologyMeta.bufferRatio === null
              ? '未提供'
              : `bufferRatio = ${formatMetaRawNumber(geologyMeta.bufferRatio)}（${formatMetaRawNumber(
                  geologyMeta.bufferRatio * 100,
                )}%）`
          "
        >
          {{ geologyMeta.bufferRatio === null ? '—' : formatMetaRawNumber(geologyMeta.bufferRatio) }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="scheme"
        data-geology-meta="scheme"
        :data-geology-meta-scheme-id="
          geologyMeta.schemeId === null ? '' : String(geologyMeta.schemeId)
        "
        :data-geology-meta-scheme-name="geologyMeta.schemeName ?? ''"
        :data-meta-raw="geologySchemeRaw(geologyMeta)"
        :data-meta-missing="
          geologyMeta.schemeId === null && geologyMeta.schemeName === null ? 'true' : 'false'
        "
      >
        <span class="meta-cell__label">
          配色方案
          <code class="meta-cell__key">schemeId / schemeName</code>
        </span>
        <span
          class="meta-cell__value"
          :class="{ 'is-missing': geologyMeta.schemeText === '—' }"
          :title="geologyMeta.schemeText === '—' ? '未提供' : geologyMeta.schemeText"
        >
          {{ geologyMeta.schemeText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="origin"
        data-geology-meta="origin"
        :data-geology-meta-origin="geologyOriginRaw(geologyMeta)"
        :data-meta-raw="geologyOriginRaw(geologyMeta)"
        :data-meta-missing="geologyMeta.origin === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          地理锚点
          <code class="meta-cell__key">origin (lng, lat, alt)</code>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': geologyMeta.origin === null }"
          :title="geologyMeta.originText === '—' ? '未提供' : geologyMeta.originText"
        >
          {{ geologyMeta.originText }}
        </span>
      </div>

      <div
        class="meta-cell"
        data-meta-field="elevationRange"
        data-geology-meta="elevation-range"
        :data-geology-meta-elevation-min="rawNumber(geologyMeta.elevationRange?.min ?? null)"
        :data-geology-meta-elevation-max="rawNumber(geologyMeta.elevationRange?.max ?? null)"
        :data-meta-raw="geologyElevationRaw(geologyMeta)"
        :data-meta-missing="geologyMeta.elevationRange === null ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          高程范围
          <code class="meta-cell__key">elevationRange</code>
        </span>
        <span
          class="meta-cell__value font-mono-code tabular-nums"
          :class="{ 'is-missing': geologyMeta.elevationRangeText === '—' }"
          :title="geologyMeta.elevationRangeText === '—' ? '未提供' : geologyMeta.elevationRangeText"
        >
          {{ geologyMeta.elevationRangeText }}
        </span>
      </div>

      <div
        v-if="geologyWarnings.length > 0"
        class="meta-cell meta-cell--wide"
        data-meta-field="warnings"
        data-geology-meta="warnings"
        :data-geology-meta-warning-count="String(geologyWarnings.length)"
        :data-meta-raw="geologyWarnings.join('|')"
      >
        <span class="meta-cell__label">
          警告
          <code class="meta-cell__key">warnings</code>
          <span class="meta-cell__count">{{ geologyWarnings.length }} 条</span>
        </span>
        <span class="meta-list">
          <span
            v-for="(warning, index) in visibleGeologyWarnings"
            :key="`${index}-${warning}`"
            class="meta-chip meta-chip--warn"
            data-geology-warning
          >
            {{ warning }}
          </span>
          <span v-if="extraGeologyWarningCount > 0" class="meta-chip meta-chip--more">
            +{{ extraGeologyWarningCount }}
          </span>
        </span>
      </div>

      <div
        class="meta-cell meta-cell--wide"
        data-meta-field="artifactKey"
        data-geology-meta="artifact"
        :data-geology-meta-artifact-key="geologyMeta.artifactKey ?? ''"
        :data-meta-raw="geologyArtifactText === '—' ? '' : geologyArtifactText"
        :data-meta-missing="geologyArtifactText === '—' ? 'true' : 'false'"
      >
        <span class="meta-cell__label">
          模型产物
          <code class="meta-cell__key">artifactKey</code>
          <span v-if="geologyArtifactSummary" class="meta-cell__count">
            {{ geologyArtifactSummary }}
          </span>
        </span>
        <span
          class="meta-cell__value font-mono-code"
          :class="{ 'is-missing': geologyArtifactText === '—' }"
          :title="geologyArtifactText === '—' ? '未提供' : geologyArtifactText"
        >
          {{ geologyArtifactText }}
        </span>
        <span v-if="geologyArtifactFiles.length > 0" class="meta-list">
          <span
            v-for="file in geologyArtifactFiles"
            :key="file.key"
            class="meta-chip"
            :data-geology-artifact-file="file.key"
          >
            {{ file.value }}
          </span>
        </span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.meta-extra {
  --meta-accent: var(--gis-accent);
  --meta-accent-soft: var(--gis-accent-soft);
  --meta-accent-border: var(--gis-border-strong);
  padding: 12px;
  border: 1px solid var(--gis-border);
  border-radius: 12px;
  background: linear-gradient(180deg, var(--gis-card-elevated) 0%, var(--gis-card) 100%);
}

.meta-extra--three {
  --meta-accent: #a78bfa;
  --meta-accent-soft: rgba(139, 92, 246, 0.14);
  --meta-accent-border: rgba(167, 139, 250, 0.4);
}

.meta-extra--gravity {
  --meta-accent: #fb7185;
  --meta-accent-soft: rgba(244, 63, 94, 0.13);
  --meta-accent-border: rgba(251, 113, 133, 0.4);
}

.meta-extra--geology {
  --meta-accent: #fb923c;
  --meta-accent-soft: rgba(251, 146, 60, 0.14);
  --meta-accent-border: rgba(251, 146, 60, 0.4);
}

:global(html.light .meta-extra--three) {
  --meta-accent: #6d28d9;
  --meta-accent-soft: rgba(109, 40, 217, 0.08);
  --meta-accent-border: rgba(109, 40, 217, 0.32);
}

:global(html.light .meta-extra--gravity) {
  --meta-accent: #be123c;
  --meta-accent-soft: rgba(190, 18, 60, 0.08);
  --meta-accent-border: rgba(190, 18, 60, 0.32);
}

:global(html.light .meta-extra--geology) {
  --meta-accent: #c2410c;
  --meta-accent-soft: rgba(194, 65, 12, 0.08);
  --meta-accent-border: rgba(194, 65, 12, 0.32);
}

.meta-extra__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  margin-bottom: 8px;
}

.meta-extra__heading {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.meta-extra__bar {
  width: 3px;
  height: 11px;
  border-radius: 2px;
  background: var(--meta-accent);
  flex: none;
}

.meta-extra__title {
  color: var(--gis-text);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.meta-extra__tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border: 1px solid var(--meta-accent-border);
  border-radius: 4px;
  background: var(--meta-accent-soft);
  color: var(--meta-accent);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 9px;
  font-weight: 600;
  letter-spacing: 0.08em;
  line-height: 1.6;
}

.meta-extra__source {
  color: var(--gis-text-muted);
  font-size: 10px;
  line-height: 1.5;
}

.meta-extra__empty {
  margin: 0 0 8px;
  padding: 6px 8px;
  border: 1px dashed var(--gis-border);
  border-radius: 7px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.6;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.meta-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 7px 8px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card);
}

.meta-cell--wide {
  grid-column: 1 / -1;
}

.meta-cell__label {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 5px;
  color: var(--gis-text-secondary);
  font-size: 10px;
  line-height: 1.35;
  letter-spacing: 0.02em;
}

.meta-cell__key {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 9px;
  letter-spacing: 0;
  opacity: 0.9;
}

.meta-cell__count {
  color: var(--gis-text-muted);
  font-size: 9px;
  margin-left: auto;
}

.meta-cell__value {
  color: var(--gis-text);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.meta-cell__value.is-missing {
  color: var(--gis-text-muted);
}

.meta-value--on {
  color: var(--meta-accent);
  font-weight: 600;
}

.meta-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 2px;
  min-width: 0;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 1px 6px;
  border: 1px solid var(--gis-border);
  border-radius: 5px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.meta-chip--more {
  border-style: dashed;
  color: var(--gis-text-muted);
}

.meta-chip--warn {
  border-color: var(--gis-health-warn-border, var(--gis-border));
  background: var(--gis-health-warn-bg, var(--gis-card-elevated));
  color: var(--gis-health-warn-text, var(--gis-text-secondary));
}

@media (max-width: 360px) {
  .meta-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
