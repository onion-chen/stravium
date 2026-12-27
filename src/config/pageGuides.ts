/**
 * 页面指引（v1.11）配置：零新增第三方依赖，仅描述「步骤 + 目标选择器」。
 *
 * 约定：
 * - 目标优先使用稳定的 `data-tour="..."` 属性定位；缺失/不可见时 PageGuideTour 自动回退居中卡片。
 * - `guideId` 仅有 `console` 一类（控制台全局入门与各页重点操作，含「图层预览」重点操作），
 *   对应 localStorage 完成态键：`gis_console_tour_done_v1_${userKey}`。
 * - 控制台侧栏菜单的 `data-tour`：`menu-overview`、`menu-datasets`、`menu-dataset-{category}`（六类）、
 *   `menu-processing`、`menu-toolbox`、`menu-jobs`、
 *   `menu-layers`（图层服务）、`menu-layer-preview`（图层预览）、
 *   `menu-api-keys`。
 * - 顶栏/内容区：`topbar-guide`、`topbar-theme`、`topbar-health`、`topbar-user`、`topbar-actions`、`page-content`。
 * - 图层预览（/layers/preview）：`preview-layer-panel`、`preview-engine-bar`、`preview-stack-tab`、
 *   `preview-layer-item`；同时保留 `data-preview-*` 作为兼容后备选择器。
 */
import { GEOLOGY_WORKSPACE_ROUTES } from '@/utils/gisMeta'

/** 指引家族：决定持久化 key 前缀与门控。 */
export type GuideId = 'console'

/** 触发关闭的来源（PageGuideTour `close` 事件参数）。 */
export type GuideCloseReason = 'button' | 'esc' | 'skip'

/** 高亮前由宿主布局（ConsoleLayout）执行的展开动作。 */
export interface GuideRevealOptions {
  /** 高亮侧栏目标前展开折叠的侧栏 */
  sidebar?: boolean
  /** 高亮前确保展开的菜单 key（如 /datasets） */
  expandedKeys?: string[]
}

export interface GuideStep {
  /** 稳定步骤 id（写入 data-guide-step，便于测试与埋点） */
  id: string
  /** 卡片标题 */
  title: string
  /** 卡片说明（1-3 句，缺失目标时也应能独立读懂） */
  description: string
  /** 主目标选择器，建议 [data-tour="..."]；缺失/不可见时回退居中卡片 */
  target?: string
  /** 主目标缺失时的备选选择器（按顺序尝试） */
  fallbackTargets?: string[]
  /** 额外高亮目标（与主目标共用 highlightFrom 与 padding），用于同时圈出相邻菜单等 */
  extraTargets?: string[]
  /** 从命中元素向上查找的高亮容器（如侧栏菜单项 `.n-menu-item-content`） */
  highlightFrom?: string
  /** 高亮框向外扩展的内边距 px（默认 8） */
  padding?: number
  /** 卡片底部补充提示（可选） */
  hint?: string
  /** 高亮前需要宿主展开的界面区域（由 ConsoleLayout 的 beforeLocate 处理） */
  reveal?: GuideRevealOptions
}

/** 卡片按钮文案（可经 PageGuideTour 的 labels prop 局部覆盖）。 */
export interface GuideLabels {
  prev: string
  next: string
  complete: string
  skip: string
  close: string
  /** 进度模板，支持 {current} / {total} 占位符 */
  progress: string
}

export const DEFAULT_GUIDE_LABELS: GuideLabels = {
  prev: '上一步',
  next: '下一步',
  complete: '完成指引',
  skip: '跳过指引',
  close: '关闭页面指引',
  progress: '第 {current} / {total} 步',
}

/** 控制台顶栏「重看全局入门指引」：7 步覆盖全部核心模块。 */
export const CONSOLE_GLOBAL_GUIDE_STEPS: GuideStep[] = [
  {
    id: 'console-overview',
    title: '工作台概览',
    description:
      '控制台首页汇总数据集、异步任务与服务健康状态，并提供「快速开始」四步入口。先在这里掌握全局运行情况，再进入具体业务。',
    target: '[data-tour="menu-overview"]',
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true },
  },
  {
    id: 'console-preview',
    title: '图层预览',
    description:
      '侧栏「工作台 → 图层预览」在控制台内打开：可切换「图层目录 / 已叠加」，按类型或目录查找图层，勾选叠加当前引擎可用图层；点击行内「定位 / 复制地址 / 更多」，并在「已叠加」中调整顺序、透明度和显隐。',
    target: '[data-tour="menu-layer-preview"]',
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true },
    hint: '直接在当前控制台内切换，不会打断手头工作。',
  },
  {
    id: 'console-datasets',
    title: '六类数据集管理',
    description:
      '「数据集管理」按资产类型分为矢量、栅格数据、地形数据、三维模型、重力数据、地质模型六个分类；地质模型把数据集、地质建模与配色贴图合并在同一工作区，通过顶部页签切换。',
    target: '[data-tour="menu-datasets"]',
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true, expandedKeys: ['/datasets'] },
    hint: '进入地质模型后，可在工作区顶部切换数据集、地质建模与配色贴图。',
  },
  {
    id: 'console-processing-geology',
    title: '数据工坊与地质建模',
    description:
      '「数据工坊」把重投影、简化、裁剪、等高线、格式转换等加工算子收进 3 步向导；地质模型的地质建模与配色贴图已并入「数据集管理 → 地质模型」，可在同一工作区的页签间切换。',
    target: '[data-tour="menu-processing"]',
    extraTargets: ['[data-tour="menu-dataset-geology"]'],
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true, expandedKeys: ['/datasets'] },
  },
  {
    id: 'console-toolbox',
    title: '数据处理工具箱',
    description:
      '「数据处理工具箱」把三维数据切片、瓦片与模型后处理、影像/地形/矢量加工分成三组共 11 类工具。先设置好数据工作目录，再选工具、挑输入、调参数并提交；进度、产物路径、重试与取消都能在工具箱里直接处理。',
    target: '[data-tour="menu-toolbox"]',
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true },
  },
  {
    id: 'console-jobs',
    title: '任务中心',
    description:
      '所有异步任务在这里汇合：查看排队/运行/完成状态与进度，对失败或已取消的任务重试、对排队或运行中的任务取消；存在活动任务时每 3 秒自动轮询。',
    target: '[data-tour="menu-jobs"]',
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true },
  },
  {
    id: 'console-layers',
    title: '图层服务与图层预览',
    description:
      '「图层服务」直接展示已发布的地图与模型服务，可新建、筛选，并在服务行内点击「编辑」修改样式、版本与访问范围；「图层预览」在控制台内把已启用图层叠加到 OpenLayers / Cesium / Three.js 画布。',
    target: '[data-tour="menu-layers"]',
    extraTargets: ['[data-tour="menu-layer-preview"]'],
    highlightFrom: '.n-menu-item-content',
    reveal: { sidebar: true },
  },
  {
    id: 'console-health',
    title: '顶栏三服务探针',
    description:
      '顶栏探针聚合 API（控制面）、GDAL（计算面）、Mapnik（出图面）的连通状态；点击可展开延迟明细并重新探测 /api/v1/ping，发现异常时优先检查这里。',
    target: '[data-tour="topbar-health"]',
    fallbackTargets: ['.health-pill'],
    padding: 6,
  },
]

/** 控制台重点页面的上下文指引 key（按实际路由归并）。 */
export type ConsolePageGuideKey =
  | 'dashboard'
  | 'datasets'
  | 'processing'
  | 'toolbox'
  | 'geology'
  | 'jobs'
  | 'layers'
  | 'layer-preview'
  | 'api-keys'

export interface ConsolePageGuide {
  key: ConsolePageGuideKey
  /** 顶栏菜单展示的页面名称（如「工作台概览」「数据集管理」） */
  title: string
  /** 页面重点操作指引步骤（手动从顶栏「页面指引」打开） */
  steps: GuideStep[]
}

/** 控制台重点页面上下文指引：dashboard / datasets / processing / geology / jobs / layers / layer-preview / api-keys。 */
export const CONSOLE_PAGE_GUIDE_MAP: Record<ConsolePageGuideKey, ConsolePageGuide> = {
  dashboard: {
    key: 'dashboard',
    title: '工作台概览',
    steps: [
      {
        id: 'dashboard-hero',
        title: '欢迎区与快捷操作',
        description:
          '页头提供「刷新数据」与「上传数据集」两个快捷操作；「上传数据集」会跳转到数据集管理并按类别创建资产。',
        target: '[data-tour="dashboard-hero"]',
      },
      {
        id: 'dashboard-quick',
        title: '快速开始四步',
        description:
          '「快速开始」把上传数据 → 处理任务 → 发布图层 → 预览验证串成四步，并高亮建议的下一步；点击任一卡片可直接进入对应页面。',
        target: '[data-tour="dashboard-quick"]',
      },
      {
        id: 'dashboard-metrics',
        title: '核心指标总览',
        description:
          '「核心指标」汇总数据集（含六类分布与失败数）、异步任务、图层服务等运行数据；单个模块加载失败时可在此重试，不影响其它模块。',
        target: '[data-tour="dashboard-metrics"]',
      },
      {
        id: 'dashboard-account',
        title: '账户、主题与退出',
        description:
          '顶栏左侧的「隐藏侧栏」可把最左侧导航完全收起，再次点击即可显示，状态会记住；顶栏右侧展示当前登录账号与角色，可切换跟随系统、浅色或深色主题，或退出登录。',
        target: '[data-tour="topbar-user"]',
        fallbackTargets: ['[data-tour="topbar-actions"]'],
        padding: 6,
      },
    ],
  },
  datasets: {
    key: 'datasets',
    title: '数据集管理',
    steps: [
      {
        id: 'datasets-upload',
        title: '上传 / 新建当前类别资产',
        description:
          '当前页面对应一种数据集类别：矢量、影像、地形、模型、重力数据可点击右上角「上传…」，地质模型则点击右上角「地质建模」。进入地质模型后，可在工作区顶部的页签切换数据集、地质建模与配色贴图。',
        target: '[data-tour="datasets-upload"]',
        fallbackTargets: ['[data-tour="datasets-hero"]'],
        hint: '左侧「数据集管理」只保留六类资产，地质模型内部再通过页签切换。',
      },
      {
        id: 'datasets-filters',
        title: '状态芯片、搜索与刷新',
        description:
          '用状态芯片快速筛选（全部/就绪/处理中/失败等），结合名称搜索定位数据集；「刷新」会重新拉取当前类别的列表与计数。',
        target: '[data-tour="datasets-filters"]',
      },
      {
        id: 'datasets-list',
        title: '数据集列表与行内操作',
        description:
          '列表展示当前类别的数据集、状态与大小；点击行查看详情后可继续「去数据工坊」「发布图层」「生成白模」或「提交处理任务」，删除等危险操作需二次确认。',
        target: '[data-tour="datasets-list"]',
      },
    ],
  },
  processing: {
    key: 'processing',
    title: '数据工坊',
    steps: [
      {
        id: 'processing-hero',
        title: '数据工坊首页',
        description:
          '数据工坊把 7 个加工/分析算子收进 3 步向导：选择源数据 → 配置参数 → 确认并提交。一次只处理一个算子，任务均进入 heavy 队列。',
        target: '[data-tour="processing-hero"]',
      },
      {
        id: 'processing-tools',
        title: '选择加工工具',
        description:
          '工具按「数据加工」与「空间分析」分组，每张算子卡片标明输入/输出类型；点击卡片或「开始」进入向导。',
        target: '[data-tour="processing-tool-grid"]',
      },
      {
        id: 'processing-jobs-link',
        title: '跟踪任务进度',
        description:
          '提交后会生成异步任务。点击右上角「任务中心」或最近任务卡片的「查看全部任务」，即可查看进度、重试失败任务或取消活动任务。',
        target: '[data-tour="processing-jobs-link"]',
        fallbackTargets: ['[data-tour="processing-recent"]'],
      },
    ],
  },
  toolbox: {
    key: 'toolbox',
    title: '数据处理工具箱',
    steps: [
      {
        id: 'toolbox-toolbar',
        title: '数据工作目录',
        description:
          '工具箱的输入文件与处理成果都放在这一个数据目录里。这里能看到目录位置、是否可用、剩余空间和标准子目录；点「数据目录设置」可以更换位置，并决定保存时是否自动建好标准子目录。',
        target: '[data-tour="toolbox-toolbar"]',
        fallbackTargets: ['[data-tour="toolbox-settings-btn"]'],
      },
      {
        id: 'toolbox-tools',
        title: '三组工具卡片',
        description:
          '三维数据切片、瓦片与模型后处理、影像/地形/矢量加工，共 11 类工具。点某张卡片的「开始处理」，在右侧选择输入、填写参数并提交。',
        target: '[data-tour="toolbox-tools"]',
        padding: 6,
      },
      {
        id: 'toolbox-jobs',
        title: '查看进度与产物',
        description:
          '提交后任务会出现在这里：看进度与状态、复制产物位置、打开详情核对参数；失败或已取消的任务可以重试，等待中或运行中的任务可以取消。有任务在跑时列表会自动刷新。',
        target: '[data-tour="toolbox-jobs"]',
        padding: 6,
      },
    ],
  },
  geology: {
    key: 'geology',
    title: '地质建模',
    steps: [
      {
        id: 'geo-workspace-tabs',
        title: '地质模型工作区',
        description:
          '地质模型已并入「数据集管理」：侧栏只需进入「数据集管理 → 地质模型」，顶部页签可在「数据集」「地质建模」「配色贴图」之间切换。',
        target: '[data-tour="geology-workspace-tabs"]',
        fallbackTargets: ['[data-tour="geo-hero"]'],
      },
      {
        id: 'geo-hero',
        title: '建模向导概览',
        description:
          '地质建模分 4 步：数据源与坐标系 → 质检 → 建模参数 → 确认提交；页头同时提供模板下载、配色贴图与数据集快捷入口。',
        target: '[data-tour="geo-hero"]',
      },
      {
        id: 'geo-mode',
        title: '数据源模式',
        description:
          '可上传新的钻孔文件（ZIP 双表 / XLSX 双表 / CSV 单表），或复用已入库的地质数据集；两种模式都要显式指定钻孔坐标的 EPSG SRID，再点击质检。',
        target: '[data-tour="geo-mode-switch"]',
        fallbackTargets: ['[data-tour="geo-hero"]'],
      },
      {
        id: 'geo-main',
        title: '按步骤质检与提交',
        description:
          '步骤条展示当前进度；质检发现阻断性错误时无法进入下一步，修正后需重新质检。确认参数后提交 build_geology_model 任务，再到任务中心跟踪并到 Three.js / Cesium 查看成果。',
        target: '[data-tour="geo-main"]',
      },
    ],
  },
  jobs: {
    key: 'jobs',
    title: '任务中心',
    steps: [
      {
        id: 'jobs-create',
        title: '新建任务入口',
        description:
          '「新建任务」跳转到数据工坊，用 3 步向导提交处理；需要手写参数时可用「高级自定义任务」直接创建。',
        target: '[data-tour="jobs-create"]',
        fallbackTargets: ['[data-tour="jobs-hero"]'],
      },
      {
        id: 'jobs-filters',
        title: '筛选与刷新',
        description:
          '按任务状态、队列（light / heavy）与数据集筛选任务，点击「刷新」重新拉取当前页数据。',
        target: '[data-tour="jobs-filters"]',
        fallbackTargets: ['[data-tour="jobs-hero"]'],
      },
      {
        id: 'jobs-list',
        title: '任务列表与行内操作',
        description:
          '列表展示任务类型、队列、状态、进度与错误信息；失败或已取消的任务可重试，排队/运行中的任务可取消；底部分页可调整每页数量。',
        target: '[data-tour="jobs-list"]',
      },
    ],
  },
  layers: {
    key: 'layers',
    title: '图层服务',
    steps: [
      {
        id: 'layers-toolbar',
        title: '筛选与发布入口',
        description:
          '按服务类型、可见性与启停状态筛选已发布服务，并刷新列表；右上角「图层预览」进入控制台内置预览页（列表行内「预览」会带上当前图层自动选中定位），「新建图层」进入发布编辑器。已发布服务直接点击行内「编辑」即可修改；页头「隐藏目录栏」可收起左侧目录，顶栏「隐藏侧栏」可收起最左侧导航。',
        target: '[data-tour="layers-toolbar"]',
      },
      {
        id: 'layers-create',
        title: '新建图层',
        description:
          '「新建图层」选择数据集与目标服务类型（WMS/WMTS、WFS、MVT、地形、3D Tiles 等），配置样式、版本与访问范围后发布上线。',
        target: '[data-tour="layers-create"]',
        fallbackTargets: ['[data-tour="layers-toolbar"]'],
      },
      {
        id: 'layers-list',
        title: '已发布服务列表与修改入口',
        description:
          '列表展示服务名称、slug、服务类型、关联数据集、样式版本、缩放层级、可见性与启停状态；直接点击行内「编辑」（或服务名称）即可修改样式与配置，另可预览（仅启用图层）、3D 预览、复制服务地址、启停或删除。',
        target: '[data-tour="layers-list"]',
      },
    ],
  },
  'layer-preview': {
    key: 'layer-preview',
    title: '图层预览',
    steps: [
      {
        id: 'preview-layer-panel',
        title: '目录与筛选',
        description:
          '左侧栏顶部可在「图层目录 / 已叠加」之间切换；「图层目录」提供搜索、按目录树下拉筛选（存在自定义目录时显示）以及「按数据类型分组 / 按目录树」视图切换，不按公开或私有筛选，私有图层只以小锁图标提示。侧栏可收起为地图左上角的「图层 (N)」按钮，也可拖拽右边缘调整宽度；顶栏「隐藏侧栏」可进一步收起最左侧导航，让画布占满宽度。',
        target: '[data-tour="preview-layer-panel"]',
        fallbackTargets: ['[data-preview-layer-panel]'],
      },
      {
        id: 'preview-engine',
        title: '切换预览引擎',
        description:
          '画布上方可切换 OpenLayers / Cesium / Three.js 预览引擎，按钮后的数量表示当前引擎可用的图层数；主列表只展示当前引擎可用的图层，其余图层收在底部「其他引擎图层」折叠区，展开后可一键切换引擎并勾选定位。',
        target: '[data-tour="preview-engine-bar"]',
        fallbackTargets: ['[data-preview-engine-bar]'],
        padding: 6,
      },
      {
        id: 'preview-stack',
        title: '管理已叠加图层',
        description:
          '切到「已叠加」可集中管理当前引擎已勾选的图层：拖拽条目调整叠加顺序，点击条目展开内联透明度滑块，用显隐开关控制显示，也可定位、移出画布或一键清空。',
        target: '[data-tour="preview-stack-tab"]',
        fallbackTargets: ['[data-tour="preview-layer-panel"]', '[data-preview-layer-panel]'],
        padding: 6,
      },
      {
        id: 'preview-layer-actions',
        title: 'Hover 图层行操作',
        description:
          '在「图层目录」中悬停或聚焦某个图层行，右侧会渐进显示「定位 / 复制地址 / 更多」：定位可缩放到图层范围，复制地址可粘贴到 QGIS / ArcGIS 等客户端，「更多」中可查看服务标识与样式版本，或直接去编辑样式；私有图层仅以小锁图标轻提示。',
        target: '[data-tour="preview-layer-item"]',
        fallbackTargets: ['[data-tour="preview-layer-panel"]', '[data-preview-layer-panel]'],
        padding: 5,
        hint: 'Three.js 预览按模型范围自动居中，不支持地理坐标定位。',
      },
    ],
  },
  'api-keys': {
    key: 'api-keys',
    title: 'API Key 管理',
    steps: [
      {
        id: 'apikeys-toolbar',
        title: '访问密钥总览',
        description:
          'API Key 用于保护私有 OGC、瓦片与三维服务；客户端请求需在请求头携带 X-API-Key，密钥明文只在签发成功时展示一次。',
        target: '[data-tour="apikeys-toolbar"]',
      },
      {
        id: 'apikeys-guide',
        title: '客户端接入指引',
        description:
          '点击「接入指引」查看 QGIS、ArcGIS、CesiumJS、MVT 与 curl 的请求头配置示例，并了解如何用 X-API-Key 查看该密钥已授权的服务。',
        target: '[data-tour="apikeys-guide"]',
        fallbackTargets: ['[data-tour="apikeys-toolbar"]'],
      },
      {
        id: 'apikeys-create',
        title: '签发新密钥',
        description:
          '点击「签发密钥」创建新密钥并设置名称、作用域、有效期与可访问的服务范围；可选择全部服务，或按服务/文件夹指定；生成后请立即复制并妥善保存明文。',
        target: '[data-tour="apikeys-create"]',
        fallbackTargets: ['[data-tour="apikeys-toolbar"]'],
      },
      {
        id: 'apikeys-list',
        title: '密钥列表与吊销',
        description:
          '列表展示密钥名称、前缀、作用域、已授权服务数、过期时间与状态；可随时点「编辑权限」调整授权范围；不再使用的密钥可吊销，吊销后使用该密钥的请求将立即失效。',
        target: '[data-tour="apikeys-list"]',
      },
    ],
  },
}

/**
 * 根据控制台路由解析当前页面的上下文指引 key。
 * 仅覆盖有稳定 data-tour 锚点的重点页面；/datasets/geology/styles、/layers/new、/layers/:id 等返回 null（仅提供全局指引）。
 * 注意：/layers/preview 必须先于 /layers 判断，且不能被 /layers* 通配吞掉。
 */
export function resolveConsolePageGuideKey(path: string): ConsolePageGuideKey | null {
  if (!path) return null
  const cleanPath = path.split(/[?#]/)[0]
  if (cleanPath === '/' || cleanPath === '') return 'dashboard'
  if (cleanPath === '/processing' || cleanPath.startsWith('/processing/')) return 'processing'
  if (cleanPath === '/toolbox' || cleanPath.startsWith('/toolbox/')) return 'toolbox'
  if (cleanPath === '/geo') return 'datasets'
  if (
    cleanPath === GEOLOGY_WORKSPACE_ROUTES.modeling ||
    cleanPath.startsWith(`${GEOLOGY_WORKSPACE_ROUTES.modeling}/`) ||
    cleanPath === '/geo/modeling' ||
    cleanPath.startsWith('/geo/modeling/')
  ) {
    return 'geology'
  }
  if (
    cleanPath === GEOLOGY_WORKSPACE_ROUTES.styles ||
    cleanPath.startsWith(`${GEOLOGY_WORKSPACE_ROUTES.styles}/`) ||
    cleanPath === '/geo/styles' ||
    cleanPath.startsWith('/geo/styles/')
  ) {
    return null
  }
  if (cleanPath === '/jobs' || cleanPath.startsWith('/jobs/')) return 'jobs'
  if (cleanPath === '/layers/preview' || cleanPath === '/layers/preview/') return 'layer-preview'
  if (cleanPath === '/layers' || cleanPath === '/layers/') return 'layers'
  if (cleanPath === '/api-keys' || cleanPath.startsWith('/api-keys/')) return 'api-keys'
  if (cleanPath.startsWith('/datasets')) return 'datasets'
  return null
}

/** 根据控制台路由返回当前页上下文指引；无对应指引时返回 null。 */
export function resolveConsolePageGuide(path: string): ConsolePageGuide | null {
  const key = resolveConsolePageGuideKey(path)
  if (!key) return null
  return CONSOLE_PAGE_GUIDE_MAP[key] ?? null
}
