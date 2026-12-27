/**
 * 数据处理工具箱（v1.11）工具参数元数据。
 *
 * 说明：
 * - 每个工具的参数键与默认值以 `GET /api/v1/admin/toolbox/tools` 返回的 `defaultParams` 为准；
 *   这里只补充面向用户的中文标签、控件类型、选项、范围与联动规则。
 * - 不在 `defaultParams` 中的字段属于可选扩展参数（如 sourceSrid、clipGeoJsonPath），
 *   用户留空时不提交；提交的值需符合控制面 `ToolboxServiceImpl` 的校验规则。
 * - 界面文案使用简洁自然的大白话，不暴露内部实现术语。
 */

export type ToolboxParamControl = 'text' | 'number' | 'switch' | 'select' | 'color'

export interface ToolboxParamOption {
  label: string
  value: string | number
}

export interface ToolboxParamField {
  key: string
  label: string
  control: ToolboxParamControl
  hint?: string
  placeholder?: string
  /** 可选字段：留空时不提交；未标 optional 的字段为必填。 */
  optional?: boolean
  min?: number
  max?: number
  step?: number
  integer?: boolean
  options?: ToolboxParamOption[]
  /** 动态选项（例如目标格式随数据类型变化）。 */
  optionsWhen?: (values: Record<string, unknown>) => ToolboxParamOption[]
  /** 不满足条件时不展示、不校验、不提交。 */
  visibleWhen?: (values: Record<string, unknown>) => boolean
  /** 值变化后联动调整其他参数。 */
  onChange?: (value: unknown, values: Record<string, unknown>) => void
  /** 额外校验，返回中文错误或 null。 */
  validate?: (value: unknown, values: Record<string, unknown>) => string | null
}

const FIELD_NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

function validateFieldName(value: unknown): string | null {
  const text = String(value ?? '').trim()
  if (!FIELD_NAME_PATTERN.test(text)) {
    return '字段名只能包含字母、数字和下划线，且不能以数字开头'
  }
  return null
}

function validateRelativeInputPath(value: unknown): string | null {
  const raw = String(value ?? '').trim()
  if (!raw) return null
  if (/^([A-Za-z]:|[\\/])/.test(raw)) return '请填写数据目录内的相对路径，例如 inputs/范围.geojson'
  const normalized = raw.replace(/\\/g, '/')
  if (normalized.split('/').includes('..')) return '路径不能包含 ..'
  if (/[<>:"|?*\u0000-\u001f]/.test(normalized)) return '路径不能包含 < > : " | ? * 等特殊字符'
  return null
}

const TEXTURE_MODES: ToolboxParamOption[] = [
  { label: '不做贴图', value: 'none' },
  { label: '简单外立面贴图', value: 'facade' },
]

const TEXTURE_FORMATS: ToolboxParamOption[] = [
  { label: '保持原格式', value: 'original' },
  { label: 'WebP（体积更小）', value: 'webp' },
  { label: 'KTX2（三维引擎常用）', value: 'ktx2' },
]

const UP_AXES: ToolboxParamOption[] = [
  { label: 'Y 轴向上', value: 'Y' },
  { label: 'Z 轴向上', value: 'Z' },
]

const POINT_COLOR_MODES: ToolboxParamOption[] = [
  { label: '按原始颜色', value: 'rgb' },
  { label: '按高程', value: 'elevation' },
  { label: '按反射强度', value: 'intensity' },
]

const TRANSFORM_MODES: ToolboxParamOption[] = [
  { label: '在原位置上偏移', value: 'offset' },
  { label: '直接设为填写的位置', value: 'absolute' },
]

const PROCESS_ACTIONS: ToolboxParamOption[] = [
  { label: '合并多个瓦片', value: 'merge' },
  { label: '二次压缩', value: 'compress' },
  { label: '升级到 1.1 版本', value: 'upgrade_1_1' },
]

const TILE_PACKAGES: ToolboxParamOption[] = [
  { label: 'MBTiles 单文件', value: 'mbtiles' },
  { label: '散列瓦片文件夹', value: 'directory' },
  { label: 'ZIP 压缩包', value: 'zip' },
]

const TILE_SCHEMES: ToolboxParamOption[] = [
  { label: 'XYZ（原点在左上）', value: 'xyz' },
  { label: 'TMS（原点在左下）', value: 'tms' },
]

const TILE_IMAGE_FORMATS: ToolboxParamOption[] = [
  { label: '保持原格式', value: 'keep' },
  { label: 'PNG', value: 'png' },
  { label: 'WebP', value: 'webp' },
  { label: 'JPG', value: 'jpg' },
]

const IMAGERY_OPS: ToolboxParamOption[] = [
  { label: '切片成瓦片', value: 'tile' },
  { label: '多幅影像镶嵌', value: 'mosaic' },
  { label: '按范围裁剪', value: 'clip' },
  { label: '去除黑边', value: 'nodata_clean' },
]

const IMAGERY_FORMATS: ToolboxParamOption[] = [
  { label: 'PNG', value: 'png' },
  { label: 'WebP', value: 'webp' },
  { label: 'JPG', value: 'jpg' },
  { label: 'GeoTIFF 单文件', value: 'geotiff' },
]

const IMAGERY_PACKAGES: ToolboxParamOption[] = [
  { label: '散列瓦片文件夹', value: 'directory' },
  { label: 'MBTiles 单文件', value: 'mbtiles' },
  { label: 'ZIP 压缩包', value: 'zip' },
  { label: '单文件成果', value: 'file' },
]

const RESAMPLINGS: ToolboxParamOption[] = [
  { label: '最近邻', value: 'nearest' },
  { label: '双线性', value: 'bilinear' },
  { label: '双三次', value: 'cubic' },
  { label: '平均值', value: 'average' },
]

const TERRAIN_FORMATS: ToolboxParamOption[] = [
  { label: 'Quantized-Mesh', value: 'quantized_mesh' },
  { label: 'Terrain-RGB', value: 'terrain_rgb' },
]

const VECTOR_TARGET_FORMATS: ToolboxParamOption[] = [
  { label: 'Shapefile', value: 'shp' },
  { label: 'GeoJSON', value: 'geojson' },
  { label: 'GeoPackage', value: 'gpkg' },
  { label: 'KML', value: 'kml' },
  { label: 'DXF', value: 'dxf' },
]

const RASTER_TARGET_FORMATS: ToolboxParamOption[] = [
  { label: 'GeoTIFF', value: 'geotiff' },
  { label: 'COG（云优化 GeoTIFF）', value: 'cog' },
  { label: 'ERDAS IMG', value: 'img' },
]

const DATA_KINDS: ToolboxParamOption[] = [
  { label: '矢量数据', value: 'vector' },
  { label: '栅格数据', value: 'raster' },
]

const DRACO_FIELD: ToolboxParamField = {
  key: 'draco',
  label: '几何压缩（Draco）',
  control: 'switch',
  hint: '开启后成果体积更小，个别旧版查看器可能打不开。',
}

const TEXTURE_FORMAT_FIELD: ToolboxParamField = {
  key: 'textureFormat',
  label: '纹理格式',
  control: 'select',
  options: TEXTURE_FORMATS,
  hint: '纹理需要更小体积时可选择 WebP 或 KTX2。',
}

const SOURCE_SRID_FIELD: ToolboxParamField = {
  key: 'sourceSrid',
  label: '源坐标系 EPSG 编号（可选）',
  control: 'number',
  optional: true,
  integer: true,
  min: 2000,
  max: 100000,
  step: 1,
  placeholder: '例如 4326',
  hint: '原始数据坐标系不是 WGS84 时填写，只填 EPSG 后面的数字。',
}

export const TOOLBOX_PARAM_FIELDS: Record<string, ToolboxParamField[]> = {
  /* ----------------------------- 三维数据切片 ----------------------------- */
  toolbox_white_model_3dtiles: [
    {
      key: 'heightField',
      label: '高度字段',
      control: 'text',
      placeholder: '例如 height',
      hint: '建筑轮廓数据里记录楼高的属性字段名；没有这个字段时按默认高度拉伸。',
      validate: validateFieldName,
    },
    {
      key: 'baseHeightField',
      label: '基底高度字段',
      control: 'text',
      optional: true,
      placeholder: '可不填，例如 base_height',
      hint: '记录建筑底部高度的字段名；不填则从地面起算。',
      validate: validateFieldName,
    },
    {
      key: 'heightScale',
      label: '高度倍数',
      control: 'number',
      min: 0.01,
      step: 0.1,
      hint: '把字段里的高度整体放大或缩小，默认 1 倍。',
    },
    {
      key: 'defaultHeight',
      label: '默认高度（米）',
      control: 'number',
      min: 0.01,
      step: 0.5,
      hint: '数据里缺少高度值时使用的拉伸高度，默认 10 米。',
    },
    {
      key: 'color',
      label: '外墙颜色',
      control: 'color',
      hint: '建筑物外立面的基础颜色。',
    },
    {
      key: 'textureMode',
      label: '外墙贴图',
      control: 'select',
      options: TEXTURE_MODES,
      hint: '选择是否给建筑外墙生成简单贴图。',
    },
    {
      key: 'lodLevels',
      label: '细节层级',
      control: 'number',
      integer: true,
      min: 1,
      max: 4,
      step: 1,
      hint: '层级越多，远处看越轻量；建议 2 级。',
    },
    {
      key: 'keepAttributes',
      label: '保留属性信息',
      control: 'switch',
      hint: '保留高度、用途等字段，方便预览时查看属性。',
    },
    DRACO_FIELD,
  ],

  toolbox_model_to_3dtiles: [
    {
      key: 'lng',
      label: '中心经度',
      control: 'number',
      optional: true,
      min: -180,
      max: 180,
      step: 0.0001,
      hint: '模型中心点所在经度，默认 116.397；留空则由工具自动处理。',
    },
    {
      key: 'lat',
      label: '中心纬度',
      control: 'number',
      optional: true,
      min: -90,
      max: 90,
      step: 0.0001,
      hint: '模型中心点所在纬度，默认 39.908；留空则由工具自动处理。',
    },
    {
      key: 'alt',
      label: '高程（米）',
      control: 'number',
      step: 1,
      hint: '模型放置位置的海拔高度，默认 0。',
    },
    {
      key: 'heading',
      label: '偏航角（度）',
      control: 'number',
      step: 1,
      hint: '绕竖直方向旋转，默认 0。',
    },
    {
      key: 'pitch',
      label: '俯仰角（度）',
      control: 'number',
      step: 1,
      hint: '前后倾斜角度，默认 0。',
    },
    {
      key: 'roll',
      label: '翻滚角（度）',
      control: 'number',
      step: 1,
      hint: '左右翻滚角度，默认 0。',
    },
    {
      key: 'scale',
      label: '缩放倍数',
      control: 'number',
      min: 0.001,
      step: 0.1,
      hint: '整体放大或缩小模型，默认 1。',
    },
    {
      key: 'upAxis',
      label: '模型向上轴',
      control: 'select',
      options: UP_AXES,
      hint: '按模型原始坐标系选择；常见 OBJ、glTF 多为 Y 轴向上。',
    },
    DRACO_FIELD,
    TEXTURE_FORMAT_FIELD,
    {
      key: 'simplifyRatio',
      label: '简化比例',
      control: 'number',
      min: 0.05,
      max: 1,
      step: 0.05,
      hint: '1 表示不简化；数值越小模型越轻，但细节也越少。',
    },
  ],

  toolbox_pointcloud_3dtiles: [
    {
      key: 'maxPointsPerTile',
      label: '单瓦片最大点数',
      control: 'number',
      integer: true,
      min: 1000,
      max: 500000,
      step: 1000,
      hint: '每个瓦片最多容纳的点数；越大细节越多，文件也越大。',
    },
    {
      key: 'colorMode',
      label: '着色方式',
      control: 'select',
      options: POINT_COLOR_MODES,
      hint: '点云没有颜色时，可以按高程或反射强度着色。',
    },
    {
      key: 'geometricErrorScale',
      label: '误差缩放倍数',
      control: 'number',
      min: 0.01,
      step: 0.1,
      hint: '控制细节切换的松紧，默认 1；数值越小越精细。',
    },
    DRACO_FIELD,
    SOURCE_SRID_FIELD,
  ],

  toolbox_osgb_3dtiles: [
    {
      key: 'lng',
      label: '中心经度（可选）',
      control: 'number',
      optional: true,
      min: -180,
      max: 180,
      step: 0.0001,
      hint: '成果落位不准确时可手动指定中心点经度；留空则使用数据自带坐标。',
    },
    {
      key: 'lat',
      label: '中心纬度（可选）',
      control: 'number',
      optional: true,
      min: -90,
      max: 90,
      step: 0.0001,
      hint: '成果落位不准确时可手动指定中心点纬度；留空则使用数据自带坐标。',
    },
    SOURCE_SRID_FIELD,
    DRACO_FIELD,
    TEXTURE_FORMAT_FIELD,
    {
      key: 'rebuildTopLod',
      label: '重建顶层细节',
      control: 'switch',
      hint: '开启后会补全顶层瓦片，加载时过渡更自然。',
    },
    {
      key: 'maxConcurrency',
      label: '同时处理的任务数',
      control: 'number',
      integer: true,
      min: 1,
      max: 16,
      step: 1,
      hint: '1 到 16 之间，机器配置高可以适当调大。',
    },
  ],

  /* --------------------------- 瓦片与模型后处理 --------------------------- */
  toolbox_3dtiles_transform: [
    {
      key: 'mode',
      label: '纠偏方式',
      control: 'select',
      options: TRANSFORM_MODES,
      hint: '偏移是在原位置上增减；指定位置则直接改为填写的经纬度。',
    },
    {
      key: 'offsetX',
      label: 'X 方向偏移（米）',
      control: 'number',
      step: 0.1,
      hint: '沿东西方向的平移量，向东为正。',
    },
    {
      key: 'offsetY',
      label: 'Y 方向偏移（米）',
      control: 'number',
      step: 0.1,
      hint: '沿南北方向的平移量，向北为正。',
    },
    {
      key: 'offsetZ',
      label: 'Z 方向偏移（米）',
      control: 'number',
      step: 0.1,
      hint: '沿高程方向的平移量，向上为正。',
    },
    {
      key: 'heading',
      label: '旋转偏航角（度）',
      control: 'number',
      step: 1,
      hint: '绕竖直方向旋转的角度，默认 0。',
    },
    {
      key: 'pitch',
      label: '旋转俯仰角（度）',
      control: 'number',
      step: 1,
      hint: '前后倾斜的角度，默认 0。',
    },
    {
      key: 'roll',
      label: '旋转翻滚角（度）',
      control: 'number',
      step: 1,
      hint: '左右翻滚的角度，默认 0。',
    },
    {
      key: 'scale',
      label: '缩放倍数',
      control: 'number',
      min: 0.001,
      step: 0.1,
      hint: '整体放大或缩小模型，默认 1。',
    },
    {
      key: 'lng',
      label: '目标中心经度（可选）',
      control: 'number',
      optional: true,
      min: -180,
      max: 180,
      step: 0.0001,
      visibleWhen: (values) => values.mode === 'absolute',
      hint: '仅「直接设为填写的位置」时需要；留空则保持原中心点经度。',
    },
    {
      key: 'lat',
      label: '目标中心纬度（可选）',
      control: 'number',
      optional: true,
      min: -90,
      max: 90,
      step: 0.0001,
      visibleWhen: (values) => values.mode === 'absolute',
      hint: '仅「直接设为填写的位置」时需要；留空则保持原中心点纬度。',
    },
  ],

  toolbox_3dtiles_process: [
    {
      key: 'action',
      label: '处理方式',
      control: 'select',
      options: PROCESS_ACTIONS,
      hint: '合并会把多个 3D Tiles 合成一个入口；压缩用于减小体积；升级用于适配 1.1 规范。',
    },
    DRACO_FIELD,
    TEXTURE_FORMAT_FIELD,
    {
      key: 'geometricError',
      label: '几何误差（可选）',
      control: 'number',
      optional: true,
      min: 0.01,
      step: 0.5,
      placeholder: '例如 16',
      hint: '留空沿用原设置；数值越大，远处细节切换得越早。',
    },
  ],

  toolbox_tiles_package: [
    {
      key: 'outputFormat',
      label: '输出格式',
      control: 'select',
      options: TILE_PACKAGES,
      hint: 'MBTiles 适合拷贝分发，文件夹适合直接发布，ZIP 便于打包。',
    },
    {
      key: 'tileScheme',
      label: '瓦片编号规则',
      control: 'select',
      options: TILE_SCHEMES,
      hint: '按目标客户端要求选择，常见 Web 地图使用 XYZ。',
    },
    {
      key: 'imageFormat',
      label: '瓦片图片格式',
      control: 'select',
      options: TILE_IMAGE_FORMATS,
      hint: '保持原格式可以避免重复压缩。',
    },
    {
      key: 'minZoom',
      label: '最小级别（可选）',
      control: 'number',
      optional: true,
      integer: true,
      min: 0,
      max: 22,
      step: 1,
      placeholder: '不填沿用原数据',
      hint: '只填最小级别时，最大级别按 18 处理。',
      validate: (value, values) => {
        const rawMax = values.maxZoom
        if ((rawMax == null || rawMax === '') && Number(value) > 18) {
          return '只填最小级别时不能大于 18（最大级别默认为 18）'
        }
        return null
      },
    },
    {
      key: 'maxZoom',
      label: '最大级别（可选）',
      control: 'number',
      optional: true,
      integer: true,
      min: 0,
      max: 22,
      step: 1,
      placeholder: '不填沿用原数据',
      hint: '只填最大级别时，最小级别按 0 处理。',
      validate: (value, values) => {
        const rawMin = values.minZoom
        if (rawMin == null || rawMin === '') return null
        return Number(value) < Number(rawMin) ? '最大级别不能小于最小级别' : null
      },
    },
  ],

  /* ------------------------ 影像、地形与矢量加工 ------------------------ */
  toolbox_imagery_process: [
    {
      key: 'operation',
      label: '处理方式',
      control: 'select',
      options: IMAGERY_OPS,
      hint: '镶嵌适合把多幅影像拼成一幅；裁剪需要提供范围文件。',
    },
    {
      key: 'minZoom',
      label: '最小级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 22,
      step: 1,
      hint: '切片的最小层级，默认 0。',
    },
    {
      key: 'maxZoom',
      label: '最大级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 22,
      step: 1,
      hint: '切片的最大层级，默认 16；越大越清晰、文件也越多。',
      validate: (value, values) => {
        const min = Number(values.minZoom)
        if (Number.isFinite(min) && Number(value) < min) return '最大级别不能小于最小级别'
        return null
      },
    },
    {
      key: 'format',
      label: '输出格式',
      control: 'select',
      options: IMAGERY_FORMATS,
      hint: '瓦片通常选 PNG 或 WebP；需要整幅成果时选 GeoTIFF。',
    },
    {
      key: 'outputPackage',
      label: '打包方式',
      control: 'select',
      options: IMAGERY_PACKAGES,
      hint: 'GeoTIFF 等单文件成果建议选「单文件成果」。',
    },
    {
      key: 'resampling',
      label: '重采样方式',
      control: 'select',
      options: RESAMPLINGS,
      hint: '缩放像素时的取样方式，一般使用双线性。',
    },
    {
      key: 'clipGeoJsonPath',
      label: '裁剪范围文件（可选）',
      control: 'text',
      optional: true,
      placeholder: '例如 inputs/范围.geojson',
      visibleWhen: (values) => values.operation === 'clip',
      hint: '填写数据目录里的 GeoJSON 范围文件相对路径；留空时按影像自身范围裁剪。',
      validate: validateRelativeInputPath,
    },
  ],

  toolbox_terrain_tiles: [
    {
      key: 'format',
      label: '地形格式',
      control: 'select',
      options: TERRAIN_FORMATS,
      hint: 'Quantized-Mesh 适合 Cesium 等三维引擎；Terrain-RGB 是常见的高程瓦片方案。',
    },
    {
      key: 'minZoom',
      label: '最小级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 18,
      step: 1,
      hint: '切片的最小层级，默认 0。',
    },
    {
      key: 'maxZoom',
      label: '最大级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 18,
      step: 1,
      hint: '切片的最大层级，默认 14；越大地形越精细。',
      validate: (value, values) => {
        const min = Number(values.minZoom)
        if (Number.isFinite(min) && Number(value) < min) return '最大级别不能小于最小级别'
        return null
      },
    },
    {
      key: 'vertexNormals',
      label: '生成顶点法线',
      control: 'switch',
      hint: '让地形光照更自然，开启后文件会略大。',
    },
    {
      key: 'waterMask',
      label: '生成水面遮罩',
      control: 'switch',
      hint: '标记水面区域，方便三维引擎渲染水面效果。',
    },
    {
      key: 'outputPackage',
      label: '打包方式',
      control: 'select',
      options: TILE_PACKAGES,
      hint: '按后续使用方式选择：直接发布选文件夹，拷贝分发选单文件或 ZIP。',
    },
  ],

  toolbox_vector_tiles: [
    {
      key: 'minZoom',
      label: '最小级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 20,
      step: 1,
      hint: '切片的最小层级，默认 0。',
    },
    {
      key: 'maxZoom',
      label: '最大级别',
      control: 'number',
      integer: true,
      min: 0,
      max: 20,
      step: 1,
      hint: '切片的最大层级，默认 14；越大细节越多。',
      validate: (value, values) => {
        const min = Number(values.minZoom)
        if (Number.isFinite(min) && Number(value) < min) return '最大级别不能小于最小级别'
        return null
      },
    },
    {
      key: 'outputPackage',
      label: '打包方式',
      control: 'select',
      options: TILE_PACKAGES,
      hint: 'MBTiles 单文件适合拷贝分发，文件夹适合直接发布，ZIP 便于打包。',
    },
    {
      key: 'simplify',
      label: '简化几何',
      control: 'switch',
      hint: '开启后去掉过密的节点，瓦片更小、加载更流畅。',
    },
  ],

  toolbox_format_reproject: [
    {
      key: 'dataKind',
      label: '数据类型',
      control: 'select',
      options: DATA_KINDS,
      hint: '按输入数据选择；切换后目标格式选项会随之变化。',
      onChange: (value, values) => {
        // 后端默认目标格式：矢量 gpkg、栅格 geotiff；切换数据类型时一并复位。
        values.targetFormat = value === 'raster' ? 'geotiff' : 'gpkg'
      },
    },
    {
      key: 'targetFormat',
      label: '目标格式',
      control: 'select',
      optionsWhen: (values) =>
        values.dataKind === 'raster' ? RASTER_TARGET_FORMATS : VECTOR_TARGET_FORMATS,
      hint: '转换后的文件格式。',
    },
    {
      key: 'targetSrid',
      label: '目标坐标系 EPSG 编号',
      control: 'number',
      integer: true,
      min: 2000,
      max: 100000,
      step: 1,
      hint: '默认 4490（CGCS2000 经纬度）；只填 EPSG 后面的数字。',
    },
    {
      key: 'encoding',
      label: '矢量属性编码',
      control: 'text',
      placeholder: 'UTF-8',
      visibleWhen: (values) => values.dataKind !== 'raster',
      hint: '输出矢量数据里属性文字的编码，中文常用 UTF-8。',
    },
    SOURCE_SRID_FIELD,
  ],
}

/** 取某工具的参数元数据（未知工具返回空数组）。 */
export function toolboxParamFieldsFor(toolType: string | null | undefined): ToolboxParamField[] {
  if (!toolType) return []
  return TOOLBOX_PARAM_FIELDS[toolType] ?? []
}

/** 字段当前是否应展示。 */
export function isToolboxParamVisible(
  field: ToolboxParamField,
  values: Record<string, unknown>,
): boolean {
  return !field.visibleWhen || field.visibleWhen(values)
}

/** 字段当前可选项（优先动态选项）。 */
export function toolboxParamOptions(
  field: ToolboxParamField,
  values: Record<string, unknown>,
): ToolboxParamOption[] {
  if (field.optionsWhen) return field.optionsWhen(values)
  return field.options ?? []
}
