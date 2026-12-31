package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/**
 * 受控的图层渲染样式配置（参考 QGIS 矢量与单波段栅格样式体系）。
 *
 * <p>保留顶层 6 个扁平字段用于向后兼容旧版配置；当配置了对应的结构化分组（{@code point}/{@code line}/{@code polygon}/{@code
 * label}/{@code categorized}/{@code graduated}/{@code ruleBased}/{@code raster}）时优先使用结构化字段。
 */
@Schema(description = "图层渲染样式配置")
public record GisStyleConfig(
    @Schema(description = "填充颜色（兼容旧版字段），十六进制如 #3B82F6") String fillColor,
    @Schema(description = "填充不透明度（兼容旧版字段），范围 0–1") Double fillOpacity,
    @Schema(description = "描边颜色（兼容旧版字段），十六进制如 #1D4ED8") String strokeColor,
    @Schema(description = "描边宽度（兼容旧版字段，像素），范围 0–20") Double strokeWidth,
    @Schema(description = "标注文本字段名（兼容旧版字段）") String labelField,
    @Schema(description = "标注文字颜色（兼容旧版字段），十六进制如 #0F172A") String labelColor,
    @Schema(description = "渲染方式：single 单一符号（默认）、categorized 分类渲染、graduated 分级渲染、rule_based 规则渲染")
        String renderMode,
    @Schema(description = "点要素符号配置") PointStyle point,
    @Schema(description = "线要素符号配置") LineStyle line,
    @Schema(description = "面要素符号配置") PolygonStyle polygon,
    @Schema(description = "文字标注排版与可见范围配置") LabelStyle label,
    @Schema(description = "分类渲染配置（renderMode=categorized 时生效）") CategorizedStyle categorized,
    @Schema(description = "分级渲染配置（renderMode=graduated 时生效）") GraduatedStyle graduated,
    @Schema(description = "规则渲染配置（renderMode=rule_based 时生效）") RuleBasedStyle ruleBased,
    @Schema(description = "影像栅格显示配置（仅 imagery 图层生效）") RasterStyle raster) {

  /** 兼容旧版 6 参数构造器，新增结构化字段默认置空。 */
  public GisStyleConfig(
      String fillColor,
      Double fillOpacity,
      String strokeColor,
      Double strokeWidth,
      String labelField,
      String labelColor) {
    this(
        fillColor,
        fillOpacity,
        strokeColor,
        strokeWidth,
        labelField,
        labelColor,
        null,
        null,
        null,
        null,
        null,
        null,
        null,
        null,
        null);
  }

  /** 兼容 14 参数构造器（无 ruleBased 字段）。 */
  public GisStyleConfig(
      String fillColor,
      Double fillOpacity,
      String strokeColor,
      Double strokeWidth,
      String labelField,
      String labelColor,
      String renderMode,
      PointStyle point,
      LineStyle line,
      PolygonStyle polygon,
      LabelStyle label,
      CategorizedStyle categorized,
      GraduatedStyle graduated,
      RasterStyle raster) {
    this(
        fillColor,
        fillOpacity,
        strokeColor,
        strokeWidth,
        labelField,
        labelColor,
        renderMode,
        point,
        line,
        polygon,
        label,
        categorized,
        graduated,
        null,
        raster);
  }

  /** 点要素符号样式配置。 */
  @Schema(description = "点要素符号样式配置")
  public record PointStyle(
      @Schema(description = "点符号形状：circle（默认）、square、diamond、triangle、star、cross") String shape,
      @Schema(description = "点符号大小（像素），范围 2–64，默认 8") Double size,
      @Schema(description = "点填充颜色，十六进制如 #3B82F6") String fillColor,
      @Schema(description = "点填充不透明度，范围 0–1，默认 0.9") Double fillOpacity,
      @Schema(description = "点描边颜色，十六进制如 #FFFFFF") String strokeColor,
      @Schema(description = "点描边宽度（像素），范围 0–10，默认 1.5") Double strokeWidth,
      @Schema(description = "点描边不透明度，范围 0–1，默认 1.0") Double strokeOpacity,
      @Schema(description = "是否允许点符号重叠，默认 true") Boolean allowOverlap,
      @Schema(description = "固定旋转角度（度），范围 -360–360，默认 0") Double rotation,
      @Schema(description = "按属性字段动态旋转角度的字段名，可选") String rotationField) {

    /** 兼容 8 参数构造器。 */
    public PointStyle(
        String shape,
        Double size,
        String fillColor,
        Double fillOpacity,
        String strokeColor,
        Double strokeWidth,
        Double strokeOpacity,
        Boolean allowOverlap) {
      this(
          shape,
          size,
          fillColor,
          fillOpacity,
          strokeColor,
          strokeWidth,
          strokeOpacity,
          allowOverlap,
          null,
          null);
    }
  }

  /** 线要素符号样式配置。 */
  @Schema(description = "线要素符号样式配置")
  public record LineStyle(
      @Schema(description = "线条颜色，十六进制如 #2563EB") String color,
      @Schema(description = "线条宽度（像素），范围 0–20，默认 2.0") Double width,
      @Schema(description = "线条不透明度，范围 0–1，默认 1.0") Double opacity,
      @Schema(description = "线型：solid（默认）、dash、dot、dash_dot、long_dash") String dashStyle,
      @Schema(description = "线端样式：round（默认）、butt、square") String lineCap,
      @Schema(description = "拐角连接样式：round（默认）、miter、bevel") String lineJoin,
      @Schema(description = "是否启用外轮廓双层描边（道路风格），默认 false") Boolean casingEnabled,
      @Schema(description = "外轮廓描边颜色，十六进制如 #FFFFFF") String casingColor,
      @Schema(description = "外轮廓单侧宽度（像素），范围 0–10，默认 1.5") Double casingWidth) {}

  /** 面要素符号样式配置。 */
  @Schema(description = "面要素符号样式配置")
  public record PolygonStyle(
      @Schema(description = "面填充颜色，十六进制如 #3B82F6") String fillColor,
      @Schema(description = "面填充不透明度，范围 0–1，默认 0.45") Double fillOpacity,
      @Schema(description = "面边界颜色，十六进制如 #1D4ED8") String strokeColor,
      @Schema(description = "面边界宽度（像素），范围 0–20，默认 1.2") Double strokeWidth,
      @Schema(description = "面边界不透明度，范围 0–1，默认 1.0") Double strokeOpacity,
      @Schema(description = "面边界线型：solid（默认）、dash、dot、dash_dot、long_dash") String strokeDashStyle,
      @Schema(
              description =
                  "面填充图案：solid（默认纯色）、hatch_45 斜线、hatch_135 反斜线、crosshatch 交叉网格、horizontal 横线、vertical 竖线、dots 点阵")
          String fillPattern,
      @Schema(description = "图案颜色，十六进制，默认跟随面边界颜色") String patternColor,
      @Schema(description = "图案间距（像素），范围 4–32，默认 10") Double patternSpacing,
      @Schema(description = "图案线宽或点半径（像素），范围 0.5–6，默认 1.2") Double patternStrokeWidth) {

    /** 兼容 6 参数构造器。 */
    public PolygonStyle(
        String fillColor,
        Double fillOpacity,
        String strokeColor,
        Double strokeWidth,
        Double strokeOpacity,
        String strokeDashStyle) {
      this(
          fillColor,
          fillOpacity,
          strokeColor,
          strokeWidth,
          strokeOpacity,
          strokeDashStyle,
          null,
          null,
          null,
          null);
    }
  }

  /** 文字标注样式与排版配置。 */
  @Schema(description = "文字标注样式与排版配置")
  public record LabelStyle(
      @Schema(description = "是否启用标注") Boolean enabled,
      @Schema(description = "用于标注文本的属性字段名") String field,
      @Schema(description = "文字颜色，十六进制如 #0F172A") String color,
      @Schema(description = "文字不透明度，范围 0–1，默认 1.0") Double opacity,
      @Schema(description = "字号（像素），范围 8–48，默认 12") Double size,
      @Schema(description = "文字描边光晕颜色，十六进制如 #FFFFFF") String haloColor,
      @Schema(description = "文字描边光晕宽度（像素），范围 0–8，默认 1.5") Double haloRadius,
      @Schema(description = "标注放置方式：point（默认）、line、interior") String placement,
      @Schema(description = "水平偏移（像素），范围 -50–50，默认 0") Double offsetX,
      @Schema(description = "垂直偏移（像素），范围 -50–50，默认 0") Double offsetY,
      @Schema(description = "是否允许标注文字重叠，默认 false") Boolean allowOverlap,
      @Schema(description = "相邻标注最小间距（像素），范围 0–200，默认 10") Double minDistance,
      @Schema(description = "开始显示标注的最小缩放层级，范围 0–22，可选") Integer minZoom,
      @Schema(description = "停止显示标注的最大缩放层级，范围 0–22，可选") Integer maxZoom,
      @Schema(description = "标注拼接模板，使用 {字段名} 占位，如 {name} ({code})，最长 120 字") String template,
      @Schema(description = "自动换行宽度（像素），0 表示不换行，范围 0–400，默认 0") Double wrapWidth,
      @Schema(description = "字符间距（像素），范围 0–20，默认 0") Double characterSpacing,
      @Schema(description = "沿线标注重复间距（像素），0 表示不重复，范围 0–1000，默认 0") Double repeatDistance,
      @Schema(description = "标注旋转角度（度），范围 -360–360，默认 0") Double rotation) {

    /** 兼容 14 参数构造器。 */
    public LabelStyle(
        Boolean enabled,
        String field,
        String color,
        Double opacity,
        Double size,
        String haloColor,
        Double haloRadius,
        String placement,
        Double offsetX,
        Double offsetY,
        Boolean allowOverlap,
        Double minDistance,
        Integer minZoom,
        Integer maxZoom) {
      this(
          enabled,
          field,
          color,
          opacity,
          size,
          haloColor,
          haloRadius,
          placement,
          offsetX,
          offsetY,
          allowOverlap,
          minDistance,
          minZoom,
          maxZoom,
          null,
          null,
          null,
          null,
          null);
    }
  }

  /** 分类渲染配置。 */
  @Schema(description = "分类渲染配置")
  public record CategorizedStyle(
      @Schema(description = "用于分类的属性字段名") String field,
      @Schema(description = "分类规则列表，最多 100 项") List<CategoryItem> items,
      @Schema(description = "未命中分类规则时是否使用兜底样式渲染，默认 true") Boolean showOther,
      @Schema(description = "兜底分类的图例名称，默认 其他") String otherLabel,
      @Schema(description = "兜底分类的符号覆盖样式") SymbolOverride otherSymbol) {}

  /** 单个分类规则项。 */
  @Schema(description = "单个分类规则项")
  public record CategoryItem(
      @Schema(description = "匹配的字段值，支持字符串、数字或布尔值") Object value,
      @Schema(description = "图例显示名称") String label,
      @Schema(description = "该分类的符号覆盖样式") SymbolOverride symbol) {}

  /** 分级渲染配置。 */
  @Schema(description = "分级渲染配置")
  public record GraduatedStyle(
      @Schema(description = "用于分级的数值属性字段名") String field,
      @Schema(description = "分级方法：equal_interval 等间距、quantile 分位数、manual 手动") String method,
      @Schema(description = "所选色带标识") String colorRamp,
      @Schema(description = "分级区间列表，最多 32 项") List<GraduatedBreak> breaks,
      @Schema(description = "未命中任何分级区间时是否使用兜底样式渲染，默认 false") Boolean showOther,
      @Schema(description = "兜底区间的图例名称") String otherLabel,
      @Schema(description = "兜底区间的符号覆盖样式") SymbolOverride otherSymbol) {}

  /** 单个分级区间项。 */
  @Schema(description = "单个分级区间项")
  public record GraduatedBreak(
      @Schema(description = "区间下界（包含），可选") Double min,
      @Schema(description = "区间上界（末段包含，其余不包含），可选") Double max,
      @Schema(description = "图例显示名称") String label,
      @Schema(description = "该区间的符号覆盖样式") SymbolOverride symbol) {}

  /** 规则渲染配置（支持属性过滤与按缩放层级分层样式）。 */
  @Schema(description = "规则渲染配置")
  public record RuleBasedStyle(
      @Schema(description = "规则列表，最多 64 条，按顺序首次命中生效") List<StyleRule> rules,
      @Schema(description = "未命中任何规则时是否使用兜底样式渲染，默认 false") Boolean showOther,
      @Schema(description = "兜底规则的图例名称，默认 其他") String otherLabel,
      @Schema(description = "兜底规则的符号覆盖样式") SymbolOverride otherSymbol) {}

  /** 单条自定义渲染规则。 */
  @Schema(description = "单条自定义渲染规则")
  public record StyleRule(
      @Schema(description = "规则名称（用于图例显示）") String name,
      @Schema(description = "是否启用该规则，默认 true") Boolean enabled,
      @Schema(description = "过滤属性字段名，留空表示仅按缩放层级匹配") String filterField,
      @Schema(description = "过滤操作符：eq、ne、gt、gte、lt、lte、in") String filterOperator,
      @Schema(description = "过滤目标值；操作符为 in 时传入数组（最多 50 项）") Object filterValue,
      @Schema(description = "最小显示缩放层级，范围 0–22，可选") Integer minZoom,
      @Schema(description = "最大显示缩放层级，范围 0–22，可选") Integer maxZoom,
      @Schema(description = "命中规则后使用的符号覆盖样式") SymbolOverride symbol) {}

  /** 分类、分级或规则项的符号覆盖样式。 */
  @Schema(description = "符号覆盖样式")
  public record SymbolOverride(
      @Schema(description = "填充颜色，十六进制如 #3B82F6") String fillColor,
      @Schema(description = "填充不透明度，范围 0–1") Double fillOpacity,
      @Schema(description = "描边或线条颜色，十六进制如 #1D4ED8") String strokeColor,
      @Schema(description = "描边或线条宽度（像素），范围 0–20") Double strokeWidth,
      @Schema(description = "描边或线条不透明度，范围 0–1") Double strokeOpacity,
      @Schema(description = "线型：solid、dash、dot、dash_dot、long_dash") String dashStyle,
      @Schema(description = "点符号大小（像素），范围 2–64") Double pointSize,
      @Schema(description = "点符号形状：circle、square、diamond、triangle、star、cross") String pointShape,
      @Schema(description = "点符号旋转角度（度），范围 -360–360") Double rotation,
      @Schema(description = "面填充图案：solid、hatch_45、hatch_135、crosshatch、horizontal、vertical、dots")
          String fillPattern,
      @Schema(description = "面填充图案颜色，十六进制") String patternColor) {

    /** 兼容 8 参数构造器。 */
    public SymbolOverride(
        String fillColor,
        Double fillOpacity,
        String strokeColor,
        Double strokeWidth,
        Double strokeOpacity,
        String dashStyle,
        Double pointSize,
        String pointShape) {
      this(
          fillColor,
          fillOpacity,
          strokeColor,
          strokeWidth,
          strokeOpacity,
          dashStyle,
          pointSize,
          pointShape,
          null,
          null,
          null);
    }
  }

  /** 影像栅格显示样式配置。 */
  @Schema(description = "影像栅格显示样式配置")
  public record RasterStyle(
      @Schema(description = "影像不透明度，范围 0–1，默认 1.0") Double opacity,
      @Schema(description = "重采样算法：near 最近邻、bilinear 双线性（默认）、lanczos 兰索斯") String scaling,
      @Schema(description = "单波段栅格伪彩色渲染配置，可选") RasterColorizer colorizer) {

    /** 兼容 2 参数构造器。 */
    public RasterStyle(Double opacity, String scaling) {
      this(opacity, scaling, null);
    }
  }

  /** 单波段栅格伪彩色色带配置。 */
  @Schema(description = "单波段栅格伪彩色色带配置")
  public record RasterColorizer(
      @Schema(description = "着色模式：linear 线性渐变（默认）、discrete 离散分级、exact 精确匹配") String mode,
      @Schema(description = "未命中或无数据像元的默认颜色，十六进制") String defaultColor,
      @Schema(description = "默认颜色不透明度，范围 0–1，默认 0.0") Double defaultOpacity,
      @Schema(description = "色带断点列表，数量 2–64 项，数值须严格递增") List<ColorStop> stops) {}

  /** 单个栅格伪彩色断点。 */
  @Schema(description = "栅格伪彩色断点")
  public record ColorStop(
      @Schema(description = "像元阈值") Double value,
      @Schema(description = "对应颜色，十六进制如 #2563EB") String color,
      @Schema(description = "不透明度，范围 0–1，默认 1.0") Double opacity,
      @Schema(description = "图例显示名称") String label) {}
}
