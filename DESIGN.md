---
name: Stravium
description: 精密空间观测站风格的双主题地理信息管理控制台设计系统。
colors:
  electric-cyan: "#00e5ff"
  electric-cyan-hover: "#38efff"
  electric-cyan-pressed: "#06b6d4"
  cobalt-signal: "#2563eb"
  cobalt-signal-hover: "#1d4ed8"
  aurora-indigo: "#6366f1"
  sky-telemetry: "#38bdf8"
  obsidian-void: "#040711"
  deep-space-surface: "#070d1c"
  hud-slate: "#0b1426"
  hud-elevated: "#101d35"
  table-row-dark: "#0a1326"
  table-row-hover-dark: "#0d233a"
  lab-porcelain: "#f4f7fb"
  pure-lab-white: "#ffffff"
  frost-white: "#f8fafc"
  slate-mist: "#94a3b8"
  slate-muted: "#64748b"
  ink-navy: "#0f172a"
  ink-slate: "#475569"
  signal-emerald: "#10b981"
  signal-amber: "#fbbf24"
  signal-crimson: "#f43f5e"
  obsidian-ink: "#03121c"
typography:
  display:
    fontFamily: "Space Grotesk, Inter, Noto Sans SC, -apple-system, BlinkMacSystemFont, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "Space Grotesk, Inter, Noto Sans SC, -apple-system, BlinkMacSystemFont, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Inter, Noto Sans SC, -apple-system, BlinkMacSystemFont, Segoe UI, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 600
    lineHeight: 1.4
  body:
    fontFamily: "Inter, Noto Sans SC, -apple-system, BlinkMacSystemFont, Segoe UI, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "Inter, Noto Sans SC, -apple-system, BlinkMacSystemFont, Segoe UI, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "0.01em"
  mono:
    fontFamily: "JetBrains Mono, Fira Code, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.45
    fontFeature: '"tnum" 1'
rounded:
  sm: "8px"
  md: "10px"
  lg: "12px"
  pill: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  grid: "44px"
components:
  button-primary:
    backgroundColor: "{colors.electric-cyan}"
    textColor: "{colors.obsidian-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0 16px"
    height: "34px"
  button-primary-hover:
    backgroundColor: "{colors.electric-cyan-hover}"
    textColor: "{colors.obsidian-ink}"
    rounded: "{rounded.sm}"
  button-primary-light:
    backgroundColor: "{colors.cobalt-signal}"
    textColor: "{colors.pure-lab-white}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0 16px"
    height: "34px"
  button-primary-light-hover:
    backgroundColor: "{colors.cobalt-signal-hover}"
    textColor: "{colors.pure-lab-white}"
    rounded: "{rounded.sm}"
  hud-card:
    backgroundColor: "{colors.hud-slate}"
    textColor: "{colors.frost-white}"
    rounded: "{rounded.lg}"
    padding: "16px 20px"
  input-dark:
    backgroundColor: "#060d1b"
    textColor: "{colors.frost-white}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "34px"
  menu-item-active:
    backgroundColor: "rgba(0, 229, 255, 0.11)"
    textColor: "{colors.electric-cyan}"
    rounded: "{rounded.sm}"
    padding: "8px 12px"
  status-badge:
    backgroundColor: "rgba(16, 185, 129, 0.12)"
    textColor: "#6ee7b7"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  health-pill:
    backgroundColor: "{colors.deep-space-surface}"
    textColor: "{colors.frost-white}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "4px 12px"
---

# Design System: Stravium

## Overview

**Creative North Star: "Precision Geospatial Observatory（精密空间观测站）"**

本控制台服务于高频空间数据工程与运维工作，整体气质追求克制、精确、仪器感强。界面以精密坐标网格底板（44px 单元格）为空间基准，在其上铺陈半透明磨砂面板与克制的青蓝信号色，让矢量、栅格、地形、三维模型、重力场与地质模型六大空间资产的状态、参数与预览始终占据视觉中心。

系统原生提供双极性主题：默认深色模式（Obsidian Void + Electric Cyan）用于长时间值守与 2D/3D 地图场景对比；浅色模式（Lab Porcelain + Cobalt Signal，晨光实验室）用于高亮度办公环境。两套主题共享同一套圆角阶梯、间距节奏与交互反馈，避免视觉割裂。我们明确拒绝炫技大屏式的五彩霓虹堆砌、无主次装饰与过度游戏化光效——一切高亮、角标与动效都必须指向可操作的控件或实时状态。

**Key Characteristics:**
- 以精密坐标网格底板与磨砂玻璃卡片构成层次，视觉克制、扫读高效。
- 深色（深空黑曜石 + 电光青蓝）与浅色（晨光瓷白 + 钴蓝信号）双主题严格对齐语义角色。
- 数字、延迟、坐标、版本号统一采用等宽字体并开启等宽数字（`tabular-nums`）。
- 交互反馈集中在 160ms–340ms 阻尼曲线区间，并完整支持 `prefers-reduced-motion` 降级。

## Colors

以冷调仪器底色托起单一高对比主信号色，语义状态色仅用于健康度、资产类型与任务生命周期。

### Primary
- **Electric Cyan** (`#00e5ff`): 深色主题主强调色，用于主操作按钮、激活菜单项、关键聚焦边框与角标悬停发光；悬停亮化为 **Electric Cyan Hover** (`#38efff`)，按压收敛至 **Electric Cyan Pressed** (`#06b6d4`)。
- **Cobalt Signal** (`#2563eb`): 浅色主题主强调色，替代电光青以保证白底可读性与对比度；悬停加深至 **Cobalt Signal Hover** (`#1d4ed8`)。

### Secondary
- **Aurora Indigo** (`#6366f1`): 深色主题辅助极光色，仅用于背景微弱径向氛围光（`.tech-canvas`），不作为按钮或正文颜色。
- **Sky Telemetry** (`#38bdf8`): 信息提示色与半透明描边基色（如 `rgba(56, 189, 248, 0.16)` 的默认卡片/分割线描边）。

### Neutral
- **Obsidian Void** (`#040711`): 深色画布底色，承载 `.tech-canvas` 坐标网格。
- **Deep Space Surface** (`#070d1c`): 深色侧边栏、顶栏与健康胶囊基色。
- **HUD Slate** (`#0b1426`): 深色实底卡片与磨砂卡片基准色（玻璃态为 `rgba(11, 20, 38, 0.82)`）。
- **HUD Elevated** (`#101d35`): 深色浮层与抬升卡片渐变起始色。
- **Table Row Dark** (`#0a1326`) / **Table Row Hover Dark** (`#0d233a`): 全局数据表格不透明行色（选中态 `#0f2a47`），确保固定列滚动时不透字。
- **Lab Porcelain** (`#f4f7fb`): 浅色画布底色。
- **Pure Lab White** (`#ffffff`): 浅色表面、卡片与表格行实底色（悬停 `#eff6ff`，选中 `#e8f1ff`）。
- **Frost White** (`#f8fafc`): 深色主题一级主标题与高对比文本。
- **Slate Mist** (`#94a3b8`): 深色主题二级说明文字与表头文字。
- **Slate Muted** (`#64748b`): 占位符与辅助图标弱化色。
- **Ink Navy** (`#0f172a`): 浅色主题一级文本与 Tooltip 底色。
- **Ink Slate** (`#475569`): 浅色主题二级文字与未激活菜单文本。
- **Obsidian Ink** (`#03121c`): 深色主题下电光青主按钮上的深色文字，确保足够对比度。

### Semantic Status
- **Signal Emerald** (`#10b981`): 服务健康、数据集就绪、任务成功、公开可见与启用状态（深色文字 `#6ee7b7`，浅色主题 `#059669`）。
- **Signal Amber** (`#fbbf24`): 降级警告、任务已取消、栅格/重力/3D Tiles 标签（深色文字 `#fcd34d`，浅色主题 `#d97706`）。
- **Signal Crimson** (`#f43f5e`): 服务异常、任务或入库失败、错误提示（深色文字 `#fda4af`，浅色主题 `#e11d48`）。

### Named Rules
**The Dark Ink on Cyan Rule.** 深色主题下所有使用 Electric Cyan (`#00e5ff`) 实底的主按钮必须搭配 Obsidian Ink (`#03121c`) 文字，禁止使用纯白文字导致对比度不足。

**The Opaque Table Row Rule.** 所有数据表格行（含固定列）必须使用不透明实色 Token（深色 `#0a1326` / 悬停 `#0d233a`，浅色 `#ffffff` / 悬停 `#eff6ff`），防止横向滚动时底层文字穿透重叠。

**The Dual-Polarity Parity Rule.** 新增页面与自定义组件必须同时引用 `--gis-*` CSS 变量或成对适配 `html.light`，严禁硬编码单一深色色值破坏晨光实验室模式。

## Typography

**Display / Body / Mono Fonts:** Display 使用 `Space Grotesk, Inter, Noto Sans SC` 塑造冷峻几何仪器感；正文与控件使用 `Inter, Noto Sans SC` 兼顾中英文混排清晰度；数据、接口路径与代码使用 `JetBrains Mono, Fira Code` 并强制等宽数字（`tabular-nums`）。

### Hierarchy
- **Display** (`Space Grotesk`, 600, `1.5rem` / 24px, line-height `1.25`, tracking `-0.02em`): 页面主标题与关键统计大数字。
- **Headline** (`Space Grotesk`, 600, `1.125rem` / 18px, line-height `1.35`, tracking `-0.01em`): 模块分区标题与弹窗标题。
- **Title** (`Inter, Noto Sans SC`, 600, `0.9375rem` / 15px, line-height `1.4`): 卡片标题与侧栏分组头。
- **Body** (`Inter, Noto Sans SC`, 400, `0.875rem` / 14px, line-height `1.55`): 正文说明、表单字段与列表内容。
- **Label** (`Inter, Noto Sans SC`, 600, `0.75rem` / 12px, line-height `1.35`, tracking `0.01em`): 状态徽章、按钮文案、表头与操作标签。
- **Mono** (`JetBrains Mono, Fira Code`, 500, `0.75rem` / 12px, line-height `1.45`, `font-variant-numeric: tabular-nums`): 坐标系 EPSG 码、延迟毫秒数、版本号、URL 与 JSON 预览。

## Layout

控制台采用全视口通栏应用壳（`#app > .n-config-provider { height: 100%; }`），由左侧导航栏、顶部状态栏与可滚动主内容区组成，匹配 `Operate` 操作工具模式。

- **侧边栏响应策略**：桌面端支持折叠图标态与完全隐藏态（本地记忆 `gis_console_sidebar_hidden_v1`），以便为地图、Cesium 与 Three.js 三维预览腾出最大视口；视口宽度 `<= 1024px` 时自动折叠。
- **背景坐标网格**：主内容区挂载 `.tech-canvas`，底纹由 `44px × 44px` 细网格与极缓漂移的青蓝/靛青径向微光（`22s` 周期）构成。
- **间距节奏**：遵循 `4px` / `8px` / `12px` / `16px` / `24px` 阶梯（对应紧凑图标间距、控件内距、面板间隙、卡片内边距与区块间距）。
- **断点**：沿用 Tailwind 默认断点（`sm: 640px`、`md: 768px`、`lg: 1024px`、`xl: 1280px`、`2xl: 1536px`）；顶栏服务健康胶囊在 `sm` 及以上显示。

## Elevation & Depth

本系统采用 **Layered Frosted HUD（分层磨砂 HUD）** 体系：以 `44px` 坐标网格为最底层基准，面板通过半透明渐变底色、`backdrop-filter: blur(14px)` 磨砂模糊、顶部 `1px` 内高光以及四角精密角标线拉开纵深，阴影保持克制，仅作结构托底与悬停反馈。

**Shadow Vocabulary:**
- **HUD Shadow (Dark)** (`inset 0 1px 0 rgba(125, 211, 252, 0.12), 0 12px 32px -14px rgba(0, 0, 0, 0.78)`): `.hud-card` 常态内高光与低扩散阴影。
- **HUD Glow (Dark)** (`inset 0 1px 0 rgba(103, 232, 249, 0.22), 0 14px 40px -14px rgba(0, 229, 255, 0.28)`): `.hud-card-hover:hover` 交互激活态柔光。
- **HUD Shadow (Light)** (`inset 0 1px 0 #ffffff, 0 8px 26px -14px rgba(15, 23, 42, 0.14), 0 2px 6px -2px rgba(37, 99, 235, 0.06)`): 浅色模式卡片常态轻阴影。
- **HUD Glow (Light)** (`inset 0 1px 0 #ffffff, 0 14px 34px -12px rgba(37, 99, 235, 0.2), 0 4px 12px -4px rgba(6, 182, 212, 0.12)`): 浅色模式卡片悬停柔光。
- **Map Control Shadow (Dark)** (`0 8px 24px rgba(0, 0, 0, 0.55)`): 地图浮动控件。
- **Map Control Shadow (Light)** (`0 8px 24px -4px rgba(15, 23, 42, 0.08), 0 2px 6px -1px rgba(15, 23, 42, 0.04)`): 浅色地图浮动控件。

### Named Rules
**The Corner Bracket Hierarchy Rule.** 仅对承载核心状态或可交互模块的 `.hud-card` 使用 `11px` 角标（悬停延展至 `18px` 并轻微脉动）；普通表单分区与嵌套子容器不得叠加角标，避免“框中框”视觉噪音。

## Shapes

整体采用收敛的仪器倒角语言，避免过于尖锐的硬直角或过分圆润的玩具感：

- **按钮与菜单项**（`8px` 圆角）：保持利落、紧凑的点击目标。
- **全局基础与输入框**（`10px` 圆角）：来自 Naive UI 共享 `borderRadius`。
- **卡片与 HUD 面板**（`12px` 圆角）：`.hud-card` 左上、右下角标同步贴合 `12px` 圆角。
- **状态徽章与健康胶囊**（`9999px` 全圆角）：形成与矩形结构容器鲜明区分的轻量信号标签。
- **Apple 同心圆角规范（Concentric Border Radius）**：任何嵌套在圆角容器内的色块、按钮、标签或卡片，若与外框间距为 `p`，必须满足 `r_inner = max(0, r_outer - p)` 并配合 `overflow: hidden` 裁切（如 `NColorPicker` 外框 `9px`、内边距 `3px`、色块 `6px`），严禁圆角外框内套尖锐 `0px` 直角。
- **描边**：常态使用 `1px` 半透明细线（深色 `rgba(56, 189, 248, 0.16)`，浅色 `rgba(148, 163, 184, 0.28)`），仅在悬停或激活态收紧至 `--gis-border-strong`。

## Components

### Buttons
精密干脆的触发控件，统一 `8px` 圆角、`34px` 常规高度与 `0 16px` 水平内边距。
- **深色主按钮**：Electric Cyan (`#00e5ff`) 实底 + Obsidian Ink (`#03121c`) 文字 + `1px solid rgba(0, 229, 255, 0.75)` 边框；悬停 `#38efff`，按压 `#06b6d4`。
- **浅色主按钮**：Cobalt Signal (`#2563eb`) 实底 + Pure Lab White (`#ffffff`) 文字；悬停 `#1d4ed8`，按压 `#1e40af`。
- **焦点/禁用态**：聚焦保持主色高亮边框，禁用态降透明度并禁用悬停位移。

### StatusBadge & Chips
紧凑的语义状态胶囊（`NTag` `size="small" :bordered="false" round`），全圆角 `9999px`、`2px 10px` 内边距、`12px` 字号。统一映射数据集状态、六大空间资产分类、服务协议版本、任务状态、可见性与启停状态；采用半透明语义底色与高可读前景文字（如成功态深色 `rgba(16, 185, 129, 0.12)` + `#6ee7b7`）。

### HUD Card
控制台核心信息容器，采用 `12px` 圆角、`16px 20px` 内边距、`blur(14px)` 磨砂背景与左上/右下 `11px` 角标。添加 `.hud-card-hover` 后悬停时上移 `2px`、边框高亮、角标延展至 `18px` 并启用柔光脉动。

### Inputs
沉降式表单输入控件，深色底 `#060d1b`（禁用 `#091222`），浅色底 `rgba(255, 255, 255, 0.94)`（禁用 `#eef2f7`），`10px` 圆角、`34px` 高度、`0 12px` 水平内边距，占位符使用 Slate Muted (`#64748b`)。

### Navigation & Topbar Health Pill
左侧菜单项采用 `8px` 圆角、`8px 12px` 内边距；激活态背景 `rgba(0, 229, 255, 0.11)`（浅色 `rgba(37, 99, 235, 0.09)`），文字与图标高亮为主色。顶栏右侧健康胶囊（`.health-pill`）以全圆角展示三服务聚合连通状态，正常态配声呐呼吸圆点，点击弹出 API / GDAL / Mapnik 延迟明细与重新探测入口。

### DataTable
高密度列表视图，表头深色 `#0f1c34`（文字 `#94a3b8`）、浅色 `#f1f5f9`（文字 `#475569`），字重 `600`。所有单元格背景使用不透明 `--gis-table-td-bg` Token，并统一 `background-color` 过渡。

### Modals
全局 `NModal`（`preset="card"`）在 `apps/console-web/src/assets/main.css` 中统一定义入场缩放淡入动效与角标装饰，并完整保留 `prefers-reduced-motion: reduce` 降级，严禁在单组件内重复覆盖。

## Do's and Don'ts

### Do:
- **Do** 嵌套圆角容器严格遵循同心圆角公式 `r_inner = max(0, r_outer - inset)` 并使用 `overflow: hidden` 裁切。
- **Do** 在深色主题主按钮（`#00e5ff`）上使用 Obsidian Ink（`#03121c`）文字以保证可读性。
- **Do** 对表格行与固定列统一使用 `--gis-table-td-bg` 等不透明实色 Token，避免横向滚动透字。
- **Do** 对所有数值统计、延迟毫秒数、EPSG 编码与版本号应用 `font-mono-code` 或 `tabular-nums`。
- **Do** 让所有 `NModal` 统一继承 `src/assets/main.css` 的全局动效，并保留 `prefers-reduced-motion` 降级。
- **Do** 在界面提示、空状态与报错文案中使用简洁自然的简体中文大白话，不暴露内部技术术语。

### Don't:
- **Don't** 在单组件内覆盖 `.n-modal` 的 `::before` / `::after` 或重复实现弹窗入场动效。
- **Don't** 在已经处于 `.hud-card` 内部的子容器上再嵌套带角标的 `.hud-card`，避免视觉噪音与框中框。
- **Don't** 在面向用户的文案中暴露 `metaJson`、`style_json`、`styleVersion`、`Mapnik XML`、`RustFS`、`heavy 队列` 等内部字段或组件名。
- **Don't** 硬编码仅适配深色模式的静态颜色（必须成对支持 `html.light` 或使用 `--gis-*` 变量）。
- **Don't** 引入炫技大屏式的五彩霓虹渐变、无意义发光边框或长时间循环弹跳动效。
