package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/**
 * 受控的图层渲染样式配置（参考 QGIS 矢量样式体系，兼容 vector 与 imagery 图层）。
 *
 * <p>保留顶层 6 个扁平字段用于向后兼容旧版配置；当配置了对应的结构化分组（{@code point}/{@code line}/{@code polygon}/{@code
 * label}/{@code categorized}/{@code graduated}/{@code raster}）时优先使用结构化字段。
 */
@Schema(description = "图层渲染样式配置")
public record GisStyleConfig(
    @Schema(description = "填充颜色（兼容旧版字段），十六进制如 #3B82F6") String fillColor,
    @Schema(description = "填充不透明度（兼容旧版字段），范围 0–1") Double fillOpacity,
    @Schema(description = "描边颜色（兼容旧版字段），十六进制如 #1D4ED8") String strokeColor,
    @Schema(description = "描边宽度（兼容旧版字段，像素），范围 0–20") Double strokeWidth,
    @Schema(description = "标注文本字段名（兼容旧版字段）") String labelField,
    @Schema(description = "标注文字颜色（兼容旧版字段），十六进制如 #0F172A") String labelColor,
    @Schema(description = "渲染方式：single 单一符号（默认）、categorized 分类渲染、graduated 分级渲染") String renderMode,
    @Schema(description = "点要素符号配置") PointStyle point,
    @Schema(description = "线要素符号配置") LineStyle line,
    @Schema(description = "面要素符号配置") PolygonStyle polygon,
    @Schema(description = "文字标注排版与可见范围配置") LabelStyle label,
    @Schema(description = "分类渲染配置（renderMode=categorized 时生效）") CategorizedStyle categorized,
    @Schema(description = "分级渲染配置（renderMode=graduated 时生效）") GraduatedStyle graduated,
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
        null);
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
      @Schema(description = "是否允许点符号重叠，默认 true") Boolean allowOverlap) {}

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
      @Schema(description = "面边界线型：solid（默认）、dash、dot、dash_dot、long_dash")
          String strokeDashStyle) {}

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
      @Schema(description = "停止显示标注的最大缩放层级，范围 0–22，可选") Integer maxZoom) {}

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

  /** 分类或分级项的符号覆盖样式。 */
  @Schema(description = "符号覆盖样式")
  public record SymbolOverride(
      @Schema(description = "填充颜色，十六进制如 #3B82F6") String fillColor,
      @Schema(description = "填充不透明度，范围 0–1") Double fillOpacity,
      @Schema(description = "描边或线条颜色，十六进制如 #1D4ED8") String strokeColor,
      @Schema(description = "描边或线条宽度（像素），范围 0–20") Double strokeWidth,
      @Schema(description = "描边或线条不透明度，范围 0–1") Double strokeOpacity,
      @Schema(description = "线型：solid、dash、dot、dash_dot、long_dash") String dashStyle,
      @Schema(description = "点符号大小（像素），范围 2–64") Double pointSize,
      @Schema(description = "点符号形状：circle、square、diamond、triangle、star、cross") String pointShape) {}

  /** 影像栅格显示样式配置。 */
  @Schema(description = "影像栅格显示样式配置")
  public record RasterStyle(
      @Schema(description = "影像不透明度，范围 0–1，默认 1.0") Double opacity,
      @Schema(description = "重采样算法：near 最近邻、bilinear 双线性（默认）、lanczos 兰索斯") String scaling) {}
}
