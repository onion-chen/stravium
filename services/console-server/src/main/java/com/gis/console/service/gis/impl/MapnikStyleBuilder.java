package com.gis.console.service.gis.impl;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.dto.GisStyleConfig.CategorizedStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.CategoryItem;
import com.gis.console.entity.gis.dto.GisStyleConfig.ColorStop;
import com.gis.console.entity.gis.dto.GisStyleConfig.GraduatedBreak;
import com.gis.console.entity.gis.dto.GisStyleConfig.GraduatedStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.LabelStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.LineStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.PointStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.PolygonStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.RasterColorizer;
import com.gis.console.entity.gis.dto.GisStyleConfig.RasterStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.RuleBasedStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.StyleRule;
import com.gis.console.entity.gis.dto.GisStyleConfig.SymbolOverride;
import com.gis.console.storage.ObjectStorageClient;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.text.DecimalFormat;
import java.text.DecimalFormatSymbols;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * 受控 Mapnik XML 样式生成器：仅处理 vector 与 imagery 类别，严格校验标识符并转义 XML。
 *
 * <p>矢量样式参考 QGIS 分层设计，拆分为面、线、点、标注四个独立 {@code <Style>}；支持单一、分类、分级、规则渲染、
 * 面图案填充、点旋转、标注模板与排版、以及单波段栅格伪彩色着色；数据源凭据统一使用 {@code ${PG_READ_*}} 占位符。
 */
@Component
public class MapnikStyleBuilder {

  private static final Pattern COLOR_PATTERN =
      Pattern.compile("^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$");
  private static final Pattern FIELD_PATTERN = Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
  private static final Pattern VECTOR_TABLE_PATTERN = Pattern.compile("^gis_data\\.layer_[0-9]+$");
  private static final Pattern TEMPLATE_TOKEN_PATTERN = Pattern.compile("\\{([^}]+)\\}");

  private static final Set<String> RENDER_MODES =
      Set.of("single", "categorized", "graduated", "rule_based");
  private static final Set<String> POINT_SHAPES =
      Set.of("circle", "square", "diamond", "triangle", "star", "cross");
  private static final Set<String> PATTERN_TYPES =
      Set.of("solid", "hatch_45", "hatch_135", "crosshatch", "horizontal", "vertical", "dots");
  private static final Set<String> LINE_CAPS = Set.of("round", "butt", "square");
  private static final Set<String> LINE_JOINS = Set.of("round", "miter", "bevel");
  private static final Set<String> LABEL_PLACEMENTS = Set.of("point", "line", "interior");
  private static final Set<String> RASTER_SCALINGS = Set.of("near", "bilinear", "lanczos");
  private static final Set<String> COLORIZER_MODES = Set.of("linear", "discrete", "exact");
  private static final Set<String> GRADUATED_METHODS =
      Set.of("equal_interval", "quantile", "manual");
  private static final Set<String> RULE_OPERATORS =
      Set.of("eq", "ne", "gt", "gte", "lt", "lte", "in");

  private static final int MAX_CATEGORIES = 100;
  private static final int MAX_GRADUATED_BREAKS = 32;
  private static final int MAX_RULES = 64;
  private static final int MAX_IN_VALUES = 50;
  private static final int MAX_CATEGORY_VALUE_LENGTH = 200;
  private static final int MAX_TEMPLATE_LENGTH = 120;
  private static final int MIN_COLOR_STOPS = 2;
  private static final int MAX_COLOR_STOPS = 64;
  private static final double WEB_MERCATOR_ZOOM_0_SCALE = 559082264.028;

  private static final Map<String, String> DASH_ARRAYS =
      Map.of(
          "solid", "",
          "dash", "6,4",
          "dot", "2,3",
          "dash_dot", "6,3,2,3",
          "long_dash", "12,5");

  private static final Map<String, String> MARKER_SVGS =
      Map.of(
          "square",
          """
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <rect x="3" y="3" width="18" height="18" rx="2" fill="#3B82F6" stroke="#FFFFFF" stroke-width="2"/>
          </svg>
          """,
          "diamond",
          """
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <polygon points="12,2 22,12 12,22 2,12" fill="#3B82F6" stroke="#FFFFFF" stroke-width="2"/>
          </svg>
          """,
          "triangle",
          """
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <polygon points="12,3 22,20 2,20" fill="#3B82F6" stroke="#FFFFFF" stroke-width="2" stroke-linejoin="round"/>
          </svg>
          """,
          "star",
          """
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <polygon points="12,2 15.09,8.26 22,9.27 17,14.14 18.18,21.02 12,17.77 5.82,21.02 7,14.14 2,9.27 8.91,8.26" fill="#3B82F6" stroke="#FFFFFF" stroke-width="1.5" stroke-linejoin="round"/>
          </svg>
          """,
          "cross",
          """
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <path d="M9 3h6v6h6v6h-6v6H9v-6H3V9h6z" fill="#3B82F6" stroke="#FFFFFF" stroke-width="1.5" stroke-linejoin="round"/>
          </svg>
          """);

  private final String cogBucket;

  public MapnikStyleBuilder(@Value("${app.storage.s3.cog-bucket:gis-cog}") String cogBucket) {
    this.cogBucket = cogBucket;
  }

  public String build(GisDataset dataset, GisStyleConfig style, String layerSlug) {
    if (dataset == null) {
      throw new BizException(ErrorCode.VALIDATION, "数据集不能为空");
    }
    String safeName = escapeXml(layerSlug == null ? "layer" : layerSlug);
    return switch (dataset.getCategory()) {
      case "vector" -> buildVectorXml(dataset, style, safeName);
      case "imagery" -> buildImageryXml(dataset, style, safeName);
      default ->
          throw new BizException(
              ErrorCode.VALIDATION,
              "仅 vector 与 imagery 支持 Mapnik 样式 XML: " + dataset.getCategory());
    };
  }

  /**
   * 校验矢量样式配置（供 wms_wmts、mvt、wfs 与样式模板库复用同一套校验规则）。
   *
   * @param style 待校验的样式配置
   */
  public void validateVectorStyle(GisStyleConfig style) {
    if (style == null) {
      return;
    }
    String mode = resolveRenderMode(style);
    resolvePointDefaults(style);
    resolveLineDefaults(style);
    resolvePolygonDefaults(style);
    resolveLabelConfig(style);
    if ("categorized".equals(mode)) {
      validateCategorized(style.categorized());
    } else if ("graduated".equals(mode)) {
      validateGraduated(style.graduated());
    } else if ("rule_based".equals(mode)) {
      validateRuleBased(style.ruleBased());
    }
  }

  /**
   * 校验影像栅格样式配置（含伪彩色色带校验）。
   *
   * @param style 待校验的样式配置
   */
  public void validateImageryStyle(GisStyleConfig style) {
    if (style == null) {
      return;
    }
    resolveImageryConfig(style);
  }

  /**
   * 扫描样式中引用的非圆形点符号与非纯色面填充图案，返回需要同步写入对象存储的 SVG 素材映射。
   *
   * @param style 图层样式配置
   * @return 键为相对样式 XML 目录的 POSIX 路径（如 {@code markers/square.svg} 或 {@code patterns/p_xxx.svg}），值为
   *     SVG 文本
   */
  public Map<String, String> requiredMarkerAssets(GisStyleConfig style) {
    Map<String, String> assets = new LinkedHashMap<>();
    if (style == null) {
      return assets;
    }
    PointStyle point = style.point();
    if (point != null) {
      addMarkerAssetIfNeeded(assets, point.shape());
    }
    ResolvedPolygon basePolygon = resolvePolygonDefaults(style);
    addPatternAssetIfNeeded(assets, basePolygon);

    CategorizedStyle categorized = style.categorized();
    if (categorized != null) {
      if (categorized.items() != null) {
        for (CategoryItem item : categorized.items()) {
          if (item != null) {
            scanSymbolOverrideAssets(assets, basePolygon, item.symbol());
          }
        }
      }
      scanSymbolOverrideAssets(assets, basePolygon, categorized.otherSymbol());
    }
    GraduatedStyle graduated = style.graduated();
    if (graduated != null) {
      if (graduated.breaks() != null) {
        for (GraduatedBreak item : graduated.breaks()) {
          if (item != null) {
            scanSymbolOverrideAssets(assets, basePolygon, item.symbol());
          }
        }
      }
      scanSymbolOverrideAssets(assets, basePolygon, graduated.otherSymbol());
    }
    RuleBasedStyle ruleBased = style.ruleBased();
    if (ruleBased != null) {
      if (ruleBased.rules() != null) {
        for (StyleRule rule : ruleBased.rules()) {
          if (rule != null && !Boolean.FALSE.equals(rule.enabled())) {
            scanSymbolOverrideAssets(assets, basePolygon, rule.symbol());
          }
        }
      }
      scanSymbolOverrideAssets(assets, basePolygon, ruleBased.otherSymbol());
    }
    return assets;
  }

  private static void scanSymbolOverrideAssets(
      Map<String, String> assets, ResolvedPolygon basePolygon, SymbolOverride ov) {
    if (ov == null) {
      return;
    }
    addMarkerAssetIfNeeded(assets, ov.pointShape());
    if (notBlank(ov.fillPattern()) || notBlank(ov.patternColor())) {
      addPatternAssetIfNeeded(assets, applyPolygonOverride(basePolygon, ov));
    }
  }

  private static void addMarkerAssetIfNeeded(Map<String, String> assets, String shapeRaw) {
    if (shapeRaw == null || shapeRaw.isBlank()) {
      return;
    }
    String shape = shapeRaw.trim().toLowerCase(Locale.ROOT);
    if (!POINT_SHAPES.contains(shape)) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的点符号形状：" + shapeRaw);
    }
    if ("circle".equals(shape)) {
      return;
    }
    String svg = MARKER_SVGS.get(shape);
    if (svg != null) {
      assets.put("markers/" + shape + ".svg", svg);
    }
  }

  private static String addPatternAssetIfNeeded(
      Map<String, String> assets, ResolvedPolygon polygon) {
    if ("solid".equals(polygon.fillPattern())) {
      return null;
    }
    String color =
        notBlank(polygon.patternColor()) ? polygon.patternColor() : polygon.strokeColor();
    String key =
        patternRelativePath(
            polygon.fillPattern(), color, polygon.patternSpacing(), polygon.patternStrokeWidth());
    assets.computeIfAbsent(
        key,
        ignored ->
            buildPatternSvg(
                polygon.fillPattern(),
                color,
                polygon.patternSpacing(),
                polygon.patternStrokeWidth()));
    return key;
  }

  private static String patternRelativePath(
      String pattern, String color, double spacing, double strokeWidth) {
    String spec =
        pattern
            + "|"
            + color.toUpperCase(Locale.ROOT)
            + "|"
            + formatNumber(spacing)
            + "|"
            + formatNumber(strokeWidth);
    try {
      MessageDigest md = MessageDigest.getInstance("SHA-256");
      byte[] digest = md.digest(spec.getBytes(StandardCharsets.UTF_8));
      return "patterns/p_" + HexFormat.of().formatHex(digest).substring(0, 12) + ".svg";
    } catch (NoSuchAlgorithmException ex) {
      throw new IllegalStateException("SHA-256 不可用", ex);
    }
  }

  private static String buildPatternSvg(
      String pattern, String color, double spacing, double strokeWidth) {
    String s = formatNumber(spacing);
    String sw = formatNumber(strokeWidth);
    String half = formatNumber(spacing / 2.0);
    String body =
        switch (pattern) {
          case "hatch_45" ->
              "<line x1=\"0\" y1=\""
                  + s
                  + "\" x2=\""
                  + s
                  + "\" y2=\"0\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>";
          case "hatch_135" ->
              "<line x1=\"0\" y1=\"0\" x2=\""
                  + s
                  + "\" y2=\""
                  + s
                  + "\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>";
          case "crosshatch" ->
              "<line x1=\"0\" y1=\""
                  + s
                  + "\" x2=\""
                  + s
                  + "\" y2=\"0\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>"
                  + "<line x1=\"0\" y1=\"0\" x2=\""
                  + s
                  + "\" y2=\""
                  + s
                  + "\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>";
          case "horizontal" ->
              "<line x1=\"0\" y1=\""
                  + half
                  + "\" x2=\""
                  + s
                  + "\" y2=\""
                  + half
                  + "\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>";
          case "vertical" ->
              "<line x1=\""
                  + half
                  + "\" y1=\"0\" x2=\""
                  + half
                  + "\" y2=\""
                  + s
                  + "\" stroke=\""
                  + color
                  + "\" stroke-width=\""
                  + sw
                  + "\"/>";
          case "dots" ->
              "<circle cx=\""
                  + half
                  + "\" cy=\""
                  + half
                  + "\" r=\""
                  + sw
                  + "\" fill=\""
                  + color
                  + "\"/>";
          default -> throw new BizException(ErrorCode.VALIDATION, "不支持的面填充图案：" + pattern);
        };
    return "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 "
        + s
        + " "
        + s
        + "\" width=\""
        + s
        + "\" height=\""
        + s
        + "\">"
        + body
        + "</svg>";
  }

  private String buildVectorXml(GisDataset dataset, GisStyleConfig style, String safeName) {
    String tableName = dataset.getTableName();
    if (tableName == null || !VECTOR_TABLE_PATTERN.matcher(tableName).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "非法的矢量表名");
    }
    int srid = dataset.getSrid() == null ? 4326 : dataset.getSrid();

    String mode = resolveRenderMode(style);
    ResolvedPoint basePoint = resolvePointDefaults(style);
    ResolvedLine baseLine = resolveLineDefaults(style);
    ResolvedPolygon basePolygon = resolvePolygonDefaults(style);
    ResolvedLabel label = resolveLabelConfig(style);

    if ("categorized".equals(mode)) {
      validateCategorized(style.categorized());
    } else if ("graduated".equals(mode)) {
      validateGraduated(style.graduated());
    } else if ("rule_based".equals(mode)) {
      validateRuleBased(style.ruleBased());
    }

    String polygonStyleName = safeName + "_polygon";
    String lineStyleName = safeName + "_line";
    String pointStyleName = safeName + "_point";
    String labelStyleName = safeName + "_label";

    StringBuilder sb = new StringBuilder();
    sb.append("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n");
    sb.append("<Map srs=\"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1");
    sb.append(" +units=m +nadgrids=@null +wktext +no_defs\" buffer-size=\"64\">\n");

    sb.append("  <Style name=\"").append(polygonStyleName).append("\" filter-mode=\"first\">\n");
    appendGeometryRules(sb, "polygon", mode, style, basePolygon, baseLine, basePoint);
    sb.append("  </Style>\n");

    sb.append("  <Style name=\"").append(lineStyleName).append("\" filter-mode=\"first\">\n");
    appendGeometryRules(sb, "linestring", mode, style, basePolygon, baseLine, basePoint);
    sb.append("  </Style>\n");

    sb.append("  <Style name=\"").append(pointStyleName).append("\" filter-mode=\"first\">\n");
    appendGeometryRules(sb, "point", mode, style, basePolygon, baseLine, basePoint);
    sb.append("  </Style>\n");

    boolean hasLabel = label != null;
    if (hasLabel) {
      sb.append("  <Style name=\"").append(labelStyleName).append("\">\n");
      sb.append("    <Rule>\n");
      appendScaleDenominators(sb, label.minZoom(), label.maxZoom());
      appendTextSymbolizer(sb, label);
      sb.append("    </Rule>\n");
      sb.append("  </Style>\n");
    }

    sb.append("  <Layer name=\"")
        .append(safeName)
        .append("\" srs=\"+init=epsg:")
        .append(srid)
        .append("\">\n");
    sb.append("    <StyleName>").append(polygonStyleName).append("</StyleName>\n");
    sb.append("    <StyleName>").append(lineStyleName).append("</StyleName>\n");
    sb.append("    <StyleName>").append(pointStyleName).append("</StyleName>\n");
    if (hasLabel) {
      sb.append("    <StyleName>").append(labelStyleName).append("</StyleName>\n");
    }
    sb.append("    <Datasource>\n");
    sb.append("      <Parameter name=\"type\">postgis</Parameter>\n");
    sb.append("      <Parameter name=\"host\">${PG_READ_HOST}</Parameter>\n");
    sb.append("      <Parameter name=\"port\">${PG_READ_PORT}</Parameter>\n");
    sb.append("      <Parameter name=\"dbname\">${PG_READ_DB}</Parameter>\n");
    sb.append("      <Parameter name=\"user\">${PG_READ_USER}</Parameter>\n");
    sb.append("      <Parameter name=\"password\">${PG_READ_PASSWORD}</Parameter>\n");
    sb.append("      <Parameter name=\"table\">")
        .append(escapeXml(tableName))
        .append("</Parameter>\n");
    sb.append("      <Parameter name=\"geometry_field\">geom</Parameter>\n");
    sb.append("      <Parameter name=\"srid\">").append(srid).append("</Parameter>\n");
    String extent = formatExtent(dataset.getBbox());
    if (extent != null) {
      sb.append("      <Parameter name=\"extent\">").append(extent).append("</Parameter>\n");
      sb.append("      <Parameter name=\"estimate_extent\">false</Parameter>\n");
    }
    sb.append("    </Datasource>\n");
    sb.append("  </Layer>\n");
    sb.append("</Map>\n");
    return sb.toString();
  }

  private String buildImageryXml(GisDataset dataset, GisStyleConfig style, String safeName) {
    String artifactKey = ObjectStorageClient.validateRelativeKey(dataset.getArtifactKey());
    String safeBucket = ObjectStorageClient.validateRelativeKey(cogBucket);
    ResolvedImagery imagery = resolveImageryConfig(style);
    int srid = dataset.getSrid() == null ? 4326 : dataset.getSrid();

    StringBuilder sb = new StringBuilder();
    sb.append("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n");
    sb.append("<Map srs=\"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1");
    sb.append(" +units=m +nadgrids=@null +wktext +no_defs\">\n");
    sb.append("  <Style name=\"").append(safeName).append("\">\n");
    sb.append("    <Rule>\n");
    if (imagery.colorizer() == null) {
      sb.append("      <RasterSymbolizer opacity=\"")
          .append(imagery.opacity())
          .append("\" scaling=\"")
          .append(imagery.scaling())
          .append("\"/>\n");
    } else {
      ResolvedColorizer col = imagery.colorizer();
      sb.append("      <RasterSymbolizer opacity=\"")
          .append(imagery.opacity())
          .append("\" scaling=\"")
          .append(imagery.scaling())
          .append("\">\n");
      sb.append("        <RasterColorizer default-mode=\"")
          .append(col.mode())
          .append("\" default-color=\"")
          .append(toRgba(col.defaultColor(), col.defaultOpacity()))
          .append("\">\n");
      for (ResolvedColorStop stop : col.stops()) {
        sb.append("          <stop value=\"")
            .append(formatNumber(stop.value()))
            .append("\" color=\"")
            .append(toRgba(stop.color(), stop.opacity()))
            .append("\"/>\n");
      }
      sb.append("        </RasterColorizer>\n");
      sb.append("      </RasterSymbolizer>\n");
    }
    sb.append("    </Rule>\n");
    sb.append("  </Style>\n");
    sb.append("  <Layer name=\"")
        .append(safeName)
        .append("\" srs=\"+init=epsg:")
        .append(srid)
        .append("\">\n");
    sb.append("    <StyleName>").append(safeName).append("</StyleName>\n");
    sb.append("    <Datasource>\n");
    sb.append("      <Parameter name=\"type\">gdal</Parameter>\n");
    sb.append("      <Parameter name=\"file\">/vsis3/")
        .append(escapeXml(safeBucket))
        .append("/")
        .append(escapeXml(artifactKey))
        .append("</Parameter>\n");
    sb.append("    </Datasource>\n");
    sb.append("  </Layer>\n");
    sb.append("</Map>\n");
    return sb.toString();
  }

  private void appendGeometryRules(
      StringBuilder sb,
      String geomType,
      String mode,
      GisStyleConfig style,
      ResolvedPolygon basePolygon,
      ResolvedLine baseLine,
      ResolvedPoint basePoint) {
    String geomFilter = "[mapnik::geometry_type]=" + geomType;
    if ("categorized".equals(mode)) {
      CategorizedStyle cat = style.categorized();
      String field = cat.field().trim();
      for (CategoryItem item : cat.items()) {
        String filter = geomFilter + " and [" + field + "] = " + formatLiteral(item.value());
        sb.append("    <Rule>\n");
        sb.append("      <Filter>").append(escapeXml(filter)).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, item.symbol());
        sb.append("    </Rule>\n");
      }
      boolean showOther = cat.showOther() == null || cat.showOther();
      if (showOther) {
        sb.append("    <Rule>\n");
        sb.append("      <Filter>").append(geomFilter).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, cat.otherSymbol());
        sb.append("    </Rule>\n");
      }
      return;
    }

    if ("graduated".equals(mode)) {
      GraduatedStyle grad = style.graduated();
      String field = grad.field().trim();
      List<GraduatedBreak> breaks = grad.breaks();
      for (int i = 0; i < breaks.size(); i++) {
        GraduatedBreak br = breaks.get(i);
        boolean isLast = i == breaks.size() - 1;
        String filter = buildRangeFilter(geomFilter, field, br, isLast);
        sb.append("    <Rule>\n");
        sb.append("      <Filter>").append(escapeXml(filter)).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, br.symbol());
        sb.append("    </Rule>\n");
      }
      if (Boolean.TRUE.equals(grad.showOther())) {
        sb.append("    <Rule>\n");
        sb.append("      <Filter>").append(geomFilter).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, grad.otherSymbol());
        sb.append("    </Rule>\n");
      }
      return;
    }

    if ("rule_based".equals(mode)) {
      RuleBasedStyle rb = style.ruleBased();
      for (StyleRule rule : rb.rules()) {
        if (Boolean.FALSE.equals(rule.enabled())) {
          continue;
        }
        String filter = buildRuleFilter(geomFilter, rule);
        sb.append("    <Rule>\n");
        appendScaleDenominators(sb, rule.minZoom(), rule.maxZoom());
        sb.append("      <Filter>").append(escapeXml(filter)).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, rule.symbol());
        sb.append("    </Rule>\n");
      }
      if (Boolean.TRUE.equals(rb.showOther())) {
        sb.append("    <Rule>\n");
        sb.append("      <Filter>").append(geomFilter).append("</Filter>\n");
        appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, rb.otherSymbol());
        sb.append("    </Rule>\n");
      }
      return;
    }

    sb.append("    <Rule>\n");
    sb.append("      <Filter>").append(geomFilter).append("</Filter>\n");
    appendSymbolizers(sb, geomType, basePolygon, baseLine, basePoint, null);
    sb.append("    </Rule>\n");
  }

  private void appendSymbolizers(
      StringBuilder sb,
      String geomType,
      ResolvedPolygon basePolygon,
      ResolvedLine baseLine,
      ResolvedPoint basePoint,
      SymbolOverride override) {
    switch (geomType) {
      case "polygon" -> appendPolygonSymbolizers(sb, applyPolygonOverride(basePolygon, override));
      case "linestring" -> appendLineSymbolizers(sb, applyLineOverride(baseLine, override));
      case "point" -> appendPointSymbolizer(sb, applyPointOverride(basePoint, override));
      default -> {
        // unreachable
      }
    }
  }

  private static void appendPolygonSymbolizers(StringBuilder sb, ResolvedPolygon p) {
    sb.append("      <PolygonSymbolizer fill=\"")
        .append(p.fillColor())
        .append("\" fill-opacity=\"")
        .append(p.fillOpacity())
        .append("\"/>\n");
    if (!"solid".equals(p.fillPattern())) {
      String color = notBlank(p.patternColor()) ? p.patternColor() : p.strokeColor();
      String patternFile =
          patternRelativePath(p.fillPattern(), color, p.patternSpacing(), p.patternStrokeWidth());
      sb.append("      <PolygonPatternSymbolizer file=\"")
          .append(patternFile)
          .append("\" opacity=\"")
          .append(p.strokeOpacity())
          .append("\"/>\n");
    }
    if (p.strokeWidth() > 0.0 && p.strokeOpacity() > 0.0) {
      sb.append("      <LineSymbolizer stroke=\"")
          .append(p.strokeColor())
          .append("\" stroke-width=\"")
          .append(p.strokeWidth())
          .append("\" stroke-opacity=\"")
          .append(p.strokeOpacity())
          .append("\"");
      String dashArray = DASH_ARRAYS.getOrDefault(p.strokeDashStyle(), "");
      if (!dashArray.isEmpty()) {
        sb.append(" stroke-dasharray=\"").append(dashArray).append("\"");
      }
      sb.append(" stroke-linejoin=\"round\"/>\n");
    }
  }

  private static void appendLineSymbolizers(StringBuilder sb, ResolvedLine l) {
    if (l.width() <= 0.0 || l.opacity() <= 0.0) {
      return;
    }
    if (l.casingEnabled() && l.casingWidth() > 0.0) {
      double outerWidth = l.width() + l.casingWidth() * 2.0;
      sb.append("      <LineSymbolizer stroke=\"")
          .append(l.casingColor())
          .append("\" stroke-width=\"")
          .append(formatNumber(outerWidth))
          .append("\" stroke-opacity=\"")
          .append(l.opacity())
          .append("\" stroke-linecap=\"")
          .append(l.lineCap())
          .append("\" stroke-linejoin=\"")
          .append(l.lineJoin())
          .append("\"/>\n");
    }
    sb.append("      <LineSymbolizer stroke=\"")
        .append(l.color())
        .append("\" stroke-width=\"")
        .append(l.width())
        .append("\" stroke-opacity=\"")
        .append(l.opacity())
        .append("\" stroke-linecap=\"")
        .append(l.lineCap())
        .append("\" stroke-linejoin=\"")
        .append(l.lineJoin())
        .append("\"");
    String dashArray = DASH_ARRAYS.getOrDefault(l.dashStyle(), "");
    if (!dashArray.isEmpty()) {
      sb.append(" stroke-dasharray=\"").append(dashArray).append("\"");
    }
    sb.append("/>\n");
  }

  private static void appendPointSymbolizer(StringBuilder sb, ResolvedPoint pt) {
    sb.append("      <MarkersSymbolizer");
    if ("circle".equals(pt.shape())) {
      sb.append(" marker-type=\"ellipse\"");
    } else {
      sb.append(" file=\"markers/").append(pt.shape()).append(".svg\"");
    }
    sb.append(" width=\"")
        .append(pt.size())
        .append("\" height=\"")
        .append(pt.size())
        .append("\" fill=\"")
        .append(pt.fillColor())
        .append("\" fill-opacity=\"")
        .append(pt.fillOpacity())
        .append("\" stroke=\"")
        .append(pt.strokeColor())
        .append("\" stroke-width=\"")
        .append(pt.strokeWidth())
        .append("\" stroke-opacity=\"")
        .append(pt.strokeOpacity())
        .append("\" allow-overlap=\"")
        .append(pt.allowOverlap())
        .append("\"");
    if (notBlank(pt.rotationField())) {
      sb.append(" transform=\"rotate([").append(pt.rotationField()).append("])\"");
    } else if (pt.rotation() != 0.0) {
      sb.append(" transform=\"rotate(").append(formatNumber(pt.rotation())).append(")\"");
    }
    sb.append("/>\n");
  }

  private static void appendScaleDenominators(StringBuilder sb, Integer minZoom, Integer maxZoom) {
    if (minZoom != null) {
      double maxScale = (WEB_MERCATOR_ZOOM_0_SCALE / Math.pow(2.0, minZoom)) * 1.05;
      sb.append("      <MaxScaleDenominator>")
          .append(formatScale(maxScale))
          .append("</MaxScaleDenominator>\n");
    }
    if (maxZoom != null) {
      double minScale = (WEB_MERCATOR_ZOOM_0_SCALE / Math.pow(2.0, maxZoom)) * 0.95;
      sb.append("      <MinScaleDenominator>")
          .append(formatScale(minScale))
          .append("</MinScaleDenominator>\n");
    }
  }

  private static void appendTextSymbolizer(StringBuilder sb, ResolvedLabel label) {
    sb.append("      <TextSymbolizer face-name=\"Noto Sans CJK SC Regular\" size=\"")
        .append(label.size())
        .append("\" fill=\"")
        .append(label.color())
        .append("\" opacity=\"")
        .append(label.opacity())
        .append("\"");
    if (label.haloRadius() > 0.0) {
      sb.append(" halo-fill=\"")
          .append(label.haloColor())
          .append("\" halo-radius=\"")
          .append(label.haloRadius())
          .append("\"");
    }
    sb.append(" placement=\"").append(label.placement()).append("\"");
    if (label.offsetX() != 0.0) {
      sb.append(" dx=\"").append(label.offsetX()).append("\"");
    }
    if (label.offsetY() != 0.0) {
      sb.append(" dy=\"").append(label.offsetY()).append("\"");
    }
    if (label.wrapWidth() > 0.0) {
      sb.append(" wrap-width=\"").append(formatNumber(label.wrapWidth())).append("\"");
    }
    if (label.characterSpacing() > 0.0) {
      sb.append(" character-spacing=\"")
          .append(formatNumber(label.characterSpacing()))
          .append("\"");
    }
    if (label.repeatDistance() > 0.0) {
      sb.append(" spacing=\"").append(formatNumber(label.repeatDistance())).append("\"");
    }
    if (label.rotation() != 0.0) {
      sb.append(" orientation=\"").append(formatNumber(label.rotation())).append("\"");
    }
    sb.append(" allow-overlap=\"")
        .append(label.allowOverlap())
        .append("\" minimum-distance=\"")
        .append(label.minDistance())
        .append("\">")
        .append(escapeXml(label.expression()))
        .append("</TextSymbolizer>\n");
  }

  private static String buildLabelExpression(String templateRaw, String fieldRaw) {
    if (!notBlank(templateRaw)) {
      String field = safeField(fieldRaw, "非法的标注字段名");
      return "[" + field + "]";
    }
    String template = templateRaw.trim();
    if (template.length() > MAX_TEMPLATE_LENGTH) {
      throw new BizException(ErrorCode.VALIDATION, "标注模板长度不能超过 " + MAX_TEMPLATE_LENGTH);
    }
    Matcher matcher = TEMPLATE_TOKEN_PATTERN.matcher(template);
    List<String> parts = new ArrayList<>();
    int lastEnd = 0;
    boolean hasField = false;
    while (matcher.find()) {
      if (matcher.start() > lastEnd) {
        String literal = template.substring(lastEnd, matcher.start());
        parts.add(quoteStringLiteral(literal));
      }
      String field = safeField(matcher.group(1), "标注模板包含非法字段名：" + matcher.group(1));
      parts.add("[" + field + "]");
      hasField = true;
      lastEnd = matcher.end();
    }
    if (lastEnd < template.length()) {
      parts.add(quoteStringLiteral(template.substring(lastEnd)));
    }
    if (!hasField) {
      throw new BizException(ErrorCode.VALIDATION, "标注模板至少需要包含一个 {字段名} 占位符");
    }
    return String.join(" + ", parts);
  }

  private static String quoteStringLiteral(String text) {
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'";
  }

  private static String buildRangeFilter(
      String geomFilter, String field, GraduatedBreak br, boolean isLast) {
    StringBuilder expr = new StringBuilder(geomFilter);
    if (br.min() != null) {
      expr.append(" and [").append(field).append("] >= ").append(formatNumber(br.min()));
    }
    if (br.max() != null) {
      String op = isLast ? " <= " : " < ";
      expr.append(" and [").append(field).append("]").append(op).append(formatNumber(br.max()));
    }
    return expr.toString();
  }

  private static String buildRuleFilter(String geomFilter, StyleRule rule) {
    if (!notBlank(rule.filterField())) {
      return geomFilter;
    }
    String field = safeField(rule.filterField(), "规则过滤字段名不合法");
    String op =
        notBlank(rule.filterOperator())
            ? rule.filterOperator().trim().toLowerCase(Locale.ROOT)
            : "eq";
    if (!RULE_OPERATORS.contains(op)) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的规则操作符：" + rule.filterOperator());
    }
    if ("in".equals(op)) {
      if (!(rule.filterValue() instanceof Collection<?> values) || values.isEmpty()) {
        throw new BizException(ErrorCode.VALIDATION, "in 操作符需要传入非空数组");
      }
      if (values.size() > MAX_IN_VALUES) {
        throw new BizException(ErrorCode.VALIDATION, "in 操作符最多支持 " + MAX_IN_VALUES + " 个值");
      }
      List<String> clauses = new ArrayList<>(values.size());
      for (Object value : values) {
        if (value == null) {
          throw new BizException(ErrorCode.VALIDATION, "规则过滤值不能为空");
        }
        clauses.add("[" + field + "] = " + formatLiteral(value));
      }
      return geomFilter + " and (" + String.join(" or ", clauses) + ")";
    }
    if (rule.filterValue() == null) {
      throw new BizException(ErrorCode.VALIDATION, "规则过滤值不能为空");
    }
    String symbol =
        switch (op) {
          case "eq" -> "=";
          case "ne" -> "!=";
          case "gt" -> ">";
          case "gte" -> ">=";
          case "lt" -> "<";
          case "lte" -> "<=";
          default -> throw new BizException(ErrorCode.VALIDATION, "不支持的规则操作符：" + op);
        };
    return geomFilter + " and [" + field + "] " + symbol + " " + formatLiteral(rule.filterValue());
  }

  private static String formatLiteral(Object value) {
    if (value instanceof Number number) {
      double d = number.doubleValue();
      if (!Double.isFinite(d)) {
        throw new BizException(ErrorCode.VALIDATION, "规则或分类值必须是有限数值");
      }
      if (value instanceof Integer || value instanceof Long || value instanceof Short) {
        return String.valueOf(number.longValue());
      }
      return formatNumber(d);
    }
    if (value instanceof Boolean bool) {
      return bool ? "true" : "false";
    }
    if (value instanceof String str) {
      if (str.length() > MAX_CATEGORY_VALUE_LENGTH) {
        throw new BizException(ErrorCode.VALIDATION, "规则或分类值长度不能超过 " + MAX_CATEGORY_VALUE_LENGTH);
      }
      return quoteStringLiteral(str);
    }
    throw new BizException(ErrorCode.VALIDATION, "规则或分类值仅支持字符串、数字或布尔值");
  }

  private static String resolveRenderMode(GisStyleConfig style) {
    if (style == null || style.renderMode() == null || style.renderMode().isBlank()) {
      return "single";
    }
    String mode = style.renderMode().trim().toLowerCase(Locale.ROOT);
    if (!RENDER_MODES.contains(mode)) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的渲染方式：" + style.renderMode());
    }
    return mode;
  }

  private static ResolvedPoint resolvePointDefaults(GisStyleConfig style) {
    PointStyle p = style == null ? null : style.point();
    String shape = safeEnum(p == null ? null : p.shape(), POINT_SHAPES, "circle", "不支持的点符号形状");
    double size = safeRange(p == null ? null : p.size(), 2.0, 64.0, 8.0, "点符号大小必须在 2 到 64 之间");
    String fillColor =
        safeColor(
            p != null && notBlank(p.fillColor())
                ? p.fillColor()
                : (style == null ? null : style.fillColor()),
            "#3B82F6");
    double fillOpacity =
        safeRange(
            p != null && p.fillOpacity() != null
                ? p.fillOpacity()
                : (style == null ? null : style.fillOpacity()),
            0.0,
            1.0,
            0.9,
            "点填充透明度必须在 0 到 1 之间");
    String strokeColor = safeColor(p == null ? null : p.strokeColor(), "#FFFFFF");
    double strokeWidth =
        safeRange(p == null ? null : p.strokeWidth(), 0.0, 10.0, 1.5, "点描边宽度必须在 0 到 10 之间");
    double strokeOpacity =
        safeRange(p == null ? null : p.strokeOpacity(), 0.0, 1.0, 1.0, "点描边透明度必须在 0 到 1 之间");
    boolean allowOverlap = p == null || p.allowOverlap() == null || p.allowOverlap();
    double rotation =
        safeRange(p == null ? null : p.rotation(), -360.0, 360.0, 0.0, "点旋转角度必须在 -360 到 360 之间");
    String rotationField =
        p != null && notBlank(p.rotationField()) ? safeField(p.rotationField(), "点旋转字段名不合法") : null;
    return new ResolvedPoint(
        shape,
        size,
        fillColor,
        fillOpacity,
        strokeColor,
        strokeWidth,
        strokeOpacity,
        allowOverlap,
        rotation,
        rotationField);
  }

  private static ResolvedLine resolveLineDefaults(GisStyleConfig style) {
    LineStyle l = style == null ? null : style.line();
    String color =
        safeColor(
            l != null && notBlank(l.color())
                ? l.color()
                : (style == null ? null : style.strokeColor()),
            "#1D4ED8");
    double width =
        safeRange(
            l != null && l.width() != null
                ? l.width()
                : (style == null ? null : style.strokeWidth()),
            0.0,
            20.0,
            2.0,
            "线条宽度必须在 0 到 20 之间");
    double opacity = safeRange(l == null ? null : l.opacity(), 0.0, 1.0, 1.0, "线条透明度必须在 0 到 1 之间");
    String dashStyle = safeDashStyle(l == null ? null : l.dashStyle(), "solid");
    String lineCap = safeEnum(l == null ? null : l.lineCap(), LINE_CAPS, "round", "不支持的线端样式");
    String lineJoin = safeEnum(l == null ? null : l.lineJoin(), LINE_JOINS, "round", "不支持的拐角样式");
    boolean casingEnabled = l != null && Boolean.TRUE.equals(l.casingEnabled());
    String casingColor = safeColor(l == null ? null : l.casingColor(), "#FFFFFF");
    double casingWidth =
        safeRange(l == null ? null : l.casingWidth(), 0.0, 10.0, 1.5, "外轮廓描边宽度必须在 0 到 10 之间");
    return new ResolvedLine(
        color,
        width,
        opacity,
        dashStyle,
        lineCap,
        lineJoin,
        casingEnabled,
        casingColor,
        casingWidth);
  }

  private static ResolvedPolygon resolvePolygonDefaults(GisStyleConfig style) {
    PolygonStyle p = style == null ? null : style.polygon();
    String fillColor =
        safeColor(
            p != null && notBlank(p.fillColor())
                ? p.fillColor()
                : (style == null ? null : style.fillColor()),
            "#3B82F6");
    double fillOpacity =
        safeRange(
            p != null && p.fillOpacity() != null
                ? p.fillOpacity()
                : (style == null ? null : style.fillOpacity()),
            0.0,
            1.0,
            0.45,
            "填充透明度必须在 0 到 1 之间");
    String strokeColor =
        safeColor(
            p != null && notBlank(p.strokeColor())
                ? p.strokeColor()
                : (style == null ? null : style.strokeColor()),
            "#1D4ED8");
    double strokeWidth =
        safeRange(
            p != null && p.strokeWidth() != null
                ? p.strokeWidth()
                : (style == null ? null : style.strokeWidth()),
            0.0,
            20.0,
            1.2,
            "描边宽度必须在 0 到 20 之间");
    double strokeOpacity =
        safeRange(p == null ? null : p.strokeOpacity(), 0.0, 1.0, 1.0, "描边透明度必须在 0 到 1 之间");
    String strokeDashStyle = safeDashStyle(p == null ? null : p.strokeDashStyle(), "solid");
    String fillPattern =
        safeEnum(p == null ? null : p.fillPattern(), PATTERN_TYPES, "solid", "不支持的面填充图案");
    String patternColor =
        p != null && notBlank(p.patternColor()) ? safeColor(p.patternColor(), strokeColor) : null;
    double patternSpacing =
        safeRange(p == null ? null : p.patternSpacing(), 4.0, 32.0, 10.0, "图案间距必须在 4 到 32 之间");
    double patternStrokeWidth =
        safeRange(
            p == null ? null : p.patternStrokeWidth(), 0.5, 6.0, 1.2, "图案线宽或点半径必须在 0.5 到 6 之间");
    return new ResolvedPolygon(
        fillColor,
        fillOpacity,
        strokeColor,
        strokeWidth,
        strokeOpacity,
        strokeDashStyle,
        fillPattern,
        patternColor,
        patternSpacing,
        patternStrokeWidth);
  }

  private static ResolvedLabel resolveLabelConfig(GisStyleConfig style) {
    if (style == null) {
      return null;
    }
    LabelStyle l = style.label();
    if (l != null && Boolean.FALSE.equals(l.enabled())) {
      return null;
    }
    String templateRaw = l == null ? null : l.template();
    String fieldRaw = l != null && notBlank(l.field()) ? l.field() : style.labelField();
    if (!notBlank(templateRaw) && !notBlank(fieldRaw)) {
      return null;
    }
    String expression = buildLabelExpression(templateRaw, fieldRaw);
    String color =
        safeColor(l != null && notBlank(l.color()) ? l.color() : style.labelColor(), "#0F172A");
    double opacity = safeRange(l == null ? null : l.opacity(), 0.0, 1.0, 1.0, "标注透明度必须在 0 到 1 之间");
    double size = safeRange(l == null ? null : l.size(), 8.0, 48.0, 12.0, "标注字号必须在 8 到 48 之间");
    String haloColor = safeColor(l == null ? null : l.haloColor(), "#FFFFFF");
    double haloRadius =
        safeRange(l == null ? null : l.haloRadius(), 0.0, 8.0, 1.5, "标注描边宽度必须在 0 到 8 之间");
    String placement =
        safeEnum(l == null ? null : l.placement(), LABEL_PLACEMENTS, "point", "不支持的标注放置方式");
    double offsetX =
        safeRange(l == null ? null : l.offsetX(), -50.0, 50.0, 0.0, "标注水平偏移必须在 -50 到 50 之间");
    double offsetY =
        safeRange(l == null ? null : l.offsetY(), -50.0, 50.0, 0.0, "标注垂直偏移必须在 -50 到 50 之间");
    boolean allowOverlap = l != null && Boolean.TRUE.equals(l.allowOverlap());
    double minDistance =
        safeRange(l == null ? null : l.minDistance(), 0.0, 200.0, 10.0, "标注最小间距必须在 0 到 200 之间");
    Integer minZoom = l == null ? null : l.minZoom();
    Integer maxZoom = l == null ? null : l.maxZoom();
    validateZoomRange(minZoom, maxZoom, "标注");
    double wrapWidth =
        safeRange(l == null ? null : l.wrapWidth(), 0.0, 400.0, 0.0, "标注换行宽度必须在 0 到 400 之间");
    double characterSpacing =
        safeRange(l == null ? null : l.characterSpacing(), 0.0, 20.0, 0.0, "标注字符间距必须在 0 到 20 之间");
    double repeatDistance =
        safeRange(l == null ? null : l.repeatDistance(), 0.0, 1000.0, 0.0, "标注重复间距必须在 0 到 1000 之间");
    double rotation =
        safeRange(l == null ? null : l.rotation(), -360.0, 360.0, 0.0, "标注旋转角度必须在 -360 到 360 之间");
    return new ResolvedLabel(
        expression,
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
        wrapWidth,
        characterSpacing,
        repeatDistance,
        rotation);
  }

  private static ResolvedImagery resolveImageryConfig(GisStyleConfig style) {
    RasterStyle raster = style == null ? null : style.raster();
    Double opacityInput =
        raster != null && raster.opacity() != null
            ? raster.opacity()
            : (style == null ? null : style.fillOpacity());
    double opacity = safeRange(opacityInput, 0.0, 1.0, 1.0, "影像透明度必须在 0 到 1 之间");
    String scaling =
        safeEnum(
            raster == null ? null : raster.scaling(), RASTER_SCALINGS, "bilinear", "不支持的重采样算法");
    ResolvedColorizer colorizer = null;
    if (raster != null && raster.colorizer() != null) {
      RasterColorizer raw = raster.colorizer();
      String mode = safeEnum(raw.mode(), COLORIZER_MODES, "linear", "不支持的伪彩色着色模式");
      String defaultColor = safeColor(raw.defaultColor(), "#000000");
      double defaultOpacity =
          safeRange(raw.defaultOpacity(), 0.0, 1.0, 0.0, "默认颜色不透明度必须在 0 到 1 之间");
      if (raw.stops() == null
          || raw.stops().size() < MIN_COLOR_STOPS
          || raw.stops().size() > MAX_COLOR_STOPS) {
        throw new BizException(
            ErrorCode.VALIDATION,
            "伪彩色色带断点数量必须在 " + MIN_COLOR_STOPS + " 到 " + MAX_COLOR_STOPS + " 之间");
      }
      List<ResolvedColorStop> stops = new ArrayList<>(raw.stops().size());
      Double prev = null;
      for (ColorStop stop : raw.stops()) {
        if (stop == null || stop.value() == null || !Double.isFinite(stop.value())) {
          throw new BizException(ErrorCode.VALIDATION, "色带断点的数值必须为有限数字");
        }
        if (prev != null && stop.value() <= prev) {
          throw new BizException(ErrorCode.VALIDATION, "色带断点的数值必须严格递增");
        }
        String color = safeColor(stop.color(), "#3B82F6");
        double stopOpacity = safeRange(stop.opacity(), 0.0, 1.0, 1.0, "色带断点不透明度必须在 0 到 1 之间");
        stops.add(new ResolvedColorStop(stop.value(), color, stopOpacity));
        prev = stop.value();
      }
      colorizer = new ResolvedColorizer(mode, defaultColor, defaultOpacity, stops);
    }
    return new ResolvedImagery(opacity, scaling, colorizer);
  }

  private static void validateZoomRange(Integer minZoom, Integer maxZoom, String labelPrefix) {
    if (minZoom != null && (minZoom < 0 || minZoom > 22)) {
      throw new BizException(ErrorCode.VALIDATION, labelPrefix + "最小缩放层级必须在 0 到 22 之间");
    }
    if (maxZoom != null && (maxZoom < 0 || maxZoom > 22)) {
      throw new BizException(ErrorCode.VALIDATION, labelPrefix + "最大缩放层级必须在 0 到 22 之间");
    }
    if (minZoom != null && maxZoom != null && minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, labelPrefix + "最小缩放层级不能大于最大缩放层级");
    }
  }

  private static void validateCategorized(CategorizedStyle cat) {
    if (cat == null) {
      throw new BizException(ErrorCode.VALIDATION, "分类渲染配置不能为空");
    }
    safeField(cat.field(), "分类字段名不合法");
    if (cat.items() == null || cat.items().isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "请至少添加一个分类规则");
    }
    if (cat.items().size() > MAX_CATEGORIES) {
      throw new BizException(ErrorCode.VALIDATION, "分类规则最多支持 " + MAX_CATEGORIES + " 项");
    }
    for (CategoryItem item : cat.items()) {
      if (item == null || item.value() == null) {
        throw new BizException(ErrorCode.VALIDATION, "分类规则的取值不能为空");
      }
      formatLiteral(item.value());
      validateSymbolOverride(item.symbol());
    }
    validateSymbolOverride(cat.otherSymbol());
  }

  private static void validateGraduated(GraduatedStyle grad) {
    if (grad == null) {
      throw new BizException(ErrorCode.VALIDATION, "分级渲染配置不能为空");
    }
    safeField(grad.field(), "分级字段名不合法");
    if (notBlank(grad.method())) {
      String method = grad.method().trim().toLowerCase(Locale.ROOT);
      if (!GRADUATED_METHODS.contains(method)) {
        throw new BizException(ErrorCode.VALIDATION, "不支持的分级方法：" + grad.method());
      }
    }
    if (grad.breaks() == null || grad.breaks().isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "请至少添加一个分级区间");
    }
    if (grad.breaks().size() > MAX_GRADUATED_BREAKS) {
      throw new BizException(ErrorCode.VALIDATION, "分级区间最多支持 " + MAX_GRADUATED_BREAKS + " 项");
    }
    for (GraduatedBreak br : grad.breaks()) {
      if (br == null || (br.min() == null && br.max() == null)) {
        throw new BizException(ErrorCode.VALIDATION, "每个分级区间至少需要设置下界或上界");
      }
      if (br.min() != null && !Double.isFinite(br.min())) {
        throw new BizException(ErrorCode.VALIDATION, "分级区间下界必须是有限数值");
      }
      if (br.max() != null && !Double.isFinite(br.max())) {
        throw new BizException(ErrorCode.VALIDATION, "分级区间上界必须是有限数值");
      }
      if (br.min() != null && br.max() != null && br.min() > br.max()) {
        throw new BizException(ErrorCode.VALIDATION, "分级区间下界不能大于上界");
      }
      validateSymbolOverride(br.symbol());
    }
    validateSymbolOverride(grad.otherSymbol());
  }

  private static void validateRuleBased(RuleBasedStyle rb) {
    if (rb == null || rb.rules() == null || rb.rules().isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "请至少添加一条渲染规则");
    }
    if (rb.rules().size() > MAX_RULES) {
      throw new BizException(ErrorCode.VALIDATION, "渲染规则最多支持 " + MAX_RULES + " 条");
    }
    for (StyleRule rule : rb.rules()) {
      if (rule == null) {
        throw new BizException(ErrorCode.VALIDATION, "渲染规则不能为空");
      }
      validateZoomRange(rule.minZoom(), rule.maxZoom(), "规则");
      if (!Boolean.FALSE.equals(rule.enabled())) {
        buildRuleFilter("[mapnik::geometry_type]=polygon", rule);
      }
      validateSymbolOverride(rule.symbol());
    }
    validateSymbolOverride(rb.otherSymbol());
  }

  private static void validateSymbolOverride(SymbolOverride ov) {
    if (ov == null) {
      return;
    }
    if (notBlank(ov.fillColor())) {
      safeColor(ov.fillColor(), "#3B82F6");
    }
    if (ov.fillOpacity() != null) {
      safeRange(ov.fillOpacity(), 0.0, 1.0, 1.0, "填充透明度必须在 0 到 1 之间");
    }
    if (notBlank(ov.strokeColor())) {
      safeColor(ov.strokeColor(), "#1D4ED8");
    }
    if (ov.strokeWidth() != null) {
      safeRange(ov.strokeWidth(), 0.0, 20.0, 1.2, "描边宽度必须在 0 到 20 之间");
    }
    if (ov.strokeOpacity() != null) {
      safeRange(ov.strokeOpacity(), 0.0, 1.0, 1.0, "描边透明度必须在 0 到 1 之间");
    }
    if (notBlank(ov.dashStyle())) {
      safeDashStyle(ov.dashStyle(), "solid");
    }
    if (ov.pointSize() != null) {
      safeRange(ov.pointSize(), 2.0, 64.0, 8.0, "点符号大小必须在 2 到 64 之间");
    }
    if (notBlank(ov.pointShape())) {
      safeEnum(ov.pointShape(), POINT_SHAPES, "circle", "不支持的点符号形状");
    }
    if (ov.rotation() != null) {
      safeRange(ov.rotation(), -360.0, 360.0, 0.0, "点旋转角度必须在 -360 到 360 之间");
    }
    if (notBlank(ov.fillPattern())) {
      safeEnum(ov.fillPattern(), PATTERN_TYPES, "solid", "不支持的面填充图案");
    }
    if (notBlank(ov.patternColor())) {
      safeColor(ov.patternColor(), "#1D4ED8");
    }
  }

  private static ResolvedPolygon applyPolygonOverride(ResolvedPolygon base, SymbolOverride ov) {
    if (ov == null) {
      return base;
    }
    return new ResolvedPolygon(
        notBlank(ov.fillColor()) ? safeColor(ov.fillColor(), base.fillColor()) : base.fillColor(),
        ov.fillOpacity() != null ? ov.fillOpacity() : base.fillOpacity(),
        notBlank(ov.strokeColor())
            ? safeColor(ov.strokeColor(), base.strokeColor())
            : base.strokeColor(),
        ov.strokeWidth() != null ? ov.strokeWidth() : base.strokeWidth(),
        ov.strokeOpacity() != null ? ov.strokeOpacity() : base.strokeOpacity(),
        notBlank(ov.dashStyle())
            ? safeDashStyle(ov.dashStyle(), base.strokeDashStyle())
            : base.strokeDashStyle(),
        notBlank(ov.fillPattern())
            ? safeEnum(ov.fillPattern(), PATTERN_TYPES, base.fillPattern(), "不支持的面填充图案")
            : base.fillPattern(),
        notBlank(ov.patternColor())
            ? safeColor(ov.patternColor(), base.strokeColor())
            : base.patternColor(),
        base.patternSpacing(),
        base.patternStrokeWidth());
  }

  private static ResolvedLine applyLineOverride(ResolvedLine base, SymbolOverride ov) {
    if (ov == null) {
      return base;
    }
    String nextColor =
        notBlank(ov.strokeColor())
            ? safeColor(ov.strokeColor(), base.color())
            : (notBlank(ov.fillColor()) ? safeColor(ov.fillColor(), base.color()) : base.color());
    return new ResolvedLine(
        nextColor,
        ov.strokeWidth() != null ? ov.strokeWidth() : base.width(),
        ov.strokeOpacity() != null ? ov.strokeOpacity() : base.opacity(),
        notBlank(ov.dashStyle())
            ? safeDashStyle(ov.dashStyle(), base.dashStyle())
            : base.dashStyle(),
        base.lineCap(),
        base.lineJoin(),
        base.casingEnabled(),
        base.casingColor(),
        base.casingWidth());
  }

  private static ResolvedPoint applyPointOverride(ResolvedPoint base, SymbolOverride ov) {
    if (ov == null) {
      return base;
    }
    return new ResolvedPoint(
        notBlank(ov.pointShape())
            ? safeEnum(ov.pointShape(), POINT_SHAPES, base.shape(), "不支持的点符号形状")
            : base.shape(),
        ov.pointSize() != null ? ov.pointSize() : base.size(),
        notBlank(ov.fillColor()) ? safeColor(ov.fillColor(), base.fillColor()) : base.fillColor(),
        ov.fillOpacity() != null ? ov.fillOpacity() : base.fillOpacity(),
        notBlank(ov.strokeColor())
            ? safeColor(ov.strokeColor(), base.strokeColor())
            : base.strokeColor(),
        ov.strokeWidth() != null ? ov.strokeWidth() : base.strokeWidth(),
        ov.strokeOpacity() != null ? ov.strokeOpacity() : base.strokeOpacity(),
        base.allowOverlap(),
        ov.rotation() != null ? ov.rotation() : base.rotation(),
        ov.rotation() != null ? null : base.rotationField());
  }

  private static String toRgba(String hex, double opacity) {
    String clean = hex.trim().substring(1);
    if (clean.length() == 3) {
      clean =
          ""
              + clean.charAt(0)
              + clean.charAt(0)
              + clean.charAt(1)
              + clean.charAt(1)
              + clean.charAt(2)
              + clean.charAt(2);
    }
    int r = Integer.parseInt(clean.substring(0, 2), 16);
    int g = Integer.parseInt(clean.substring(2, 4), 16);
    int b = Integer.parseInt(clean.substring(4, 6), 16);
    return "rgba(" + r + "," + g + "," + b + "," + formatNumber(opacity) + ")";
  }

  private static boolean notBlank(String value) {
    return value != null && !value.isBlank();
  }

  private static String safeField(String field, String message) {
    if (field == null || field.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, message);
    }
    String trimmed = field.trim();
    if (!FIELD_PATTERN.matcher(trimmed).matches()) {
      throw new BizException(ErrorCode.VALIDATION, message);
    }
    return trimmed;
  }

  private static String safeColor(String color, String defaultColor) {
    if (color == null || color.isBlank()) {
      return defaultColor;
    }
    String trimmed = color.trim();
    if (!COLOR_PATTERN.matcher(trimmed).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "非法颜色值: " + trimmed);
    }
    return trimmed;
  }

  private static String safeDashStyle(String value, String defaultValue) {
    if (value == null || value.isBlank()) {
      return defaultValue;
    }
    String normalized = value.trim().toLowerCase(Locale.ROOT);
    if (!DASH_ARRAYS.containsKey(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的线型：" + value);
    }
    return normalized;
  }

  private static String safeEnum(
      String value, Set<String> allowed, String defaultValue, String errorPrefix) {
    if (value == null || value.isBlank()) {
      return defaultValue;
    }
    String normalized = value.trim().toLowerCase(Locale.ROOT);
    if (!allowed.contains(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, errorPrefix + "：" + value);
    }
    return normalized;
  }

  private static double safeRange(
      Double value, double min, double max, double defaultValue, String errorMessage) {
    if (value == null) {
      return defaultValue;
    }
    if (Double.isNaN(value) || Double.isInfinite(value) || value < min || value > max) {
      throw new BizException(ErrorCode.VALIDATION, errorMessage);
    }
    return value;
  }

  private static String formatNumber(double value) {
    DecimalFormatSymbols symbols = DecimalFormatSymbols.getInstance(Locale.ROOT);
    DecimalFormat df = new DecimalFormat("0.######", symbols);
    return df.format(value);
  }

  private static String formatScale(double value) {
    return String.valueOf(Math.round(value));
  }

  private static String formatExtent(Double[] bbox) {
    if (bbox == null || bbox.length != 4) {
      return null;
    }
    for (Double value : bbox) {
      if (value == null || !Double.isFinite(value)) {
        return null;
      }
    }
    return bbox[0] + "," + bbox[1] + "," + bbox[2] + "," + bbox[3];
  }

  static String escapeXml(String value) {
    return value
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\"", "&quot;")
        .replace("'", "&apos;");
  }

  private record ResolvedPoint(
      String shape,
      double size,
      String fillColor,
      double fillOpacity,
      String strokeColor,
      double strokeWidth,
      double strokeOpacity,
      boolean allowOverlap,
      double rotation,
      String rotationField) {}

  private record ResolvedLine(
      String color,
      double width,
      double opacity,
      String dashStyle,
      String lineCap,
      String lineJoin,
      boolean casingEnabled,
      String casingColor,
      double casingWidth) {}

  private record ResolvedPolygon(
      String fillColor,
      double fillOpacity,
      String strokeColor,
      double strokeWidth,
      double strokeOpacity,
      String strokeDashStyle,
      String fillPattern,
      String patternColor,
      double patternSpacing,
      double patternStrokeWidth) {}

  private record ResolvedLabel(
      String expression,
      String color,
      double opacity,
      double size,
      String haloColor,
      double haloRadius,
      String placement,
      double offsetX,
      double offsetY,
      boolean allowOverlap,
      double minDistance,
      Integer minZoom,
      Integer maxZoom,
      double wrapWidth,
      double characterSpacing,
      double repeatDistance,
      double rotation) {}

  private record ResolvedImagery(double opacity, String scaling, ResolvedColorizer colorizer) {}

  private record ResolvedColorizer(
      String mode, String defaultColor, double defaultOpacity, List<ResolvedColorStop> stops) {}

  private record ResolvedColorStop(double value, String color, double opacity) {}
}
