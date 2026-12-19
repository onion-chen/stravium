package com.onion.codelab.service.admin.impl;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.dto.GisStyleConfig;
import com.onion.codelab.storage.ObjectStorageClient;
import java.util.regex.Pattern;
import org.springframework.stereotype.Component;

/**
 * 受控 Mapnik XML 样式生成器。
 *
 * <p>严格校验数据源标识符与颜色/字段名并转义全部 XML 属性，杜绝 XXE、SSRF 与注入。矢量数据源中的数据库凭据使用占位符 （{@code ${PG_READ_*}}），由
 * {@code gis-map-server} 运行时注入只读账号。
 */
@Component
public class MapnikStyleBuilder {

  private static final Pattern COLOR_PATTERN =
      Pattern.compile("^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$");
  private static final Pattern FIELD_PATTERN = Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
  private static final Pattern VECTOR_TABLE_PATTERN = Pattern.compile("^gis_data\\.layer_[0-9]+$");

  private final String cogBucket;

  public MapnikStyleBuilder(
      @org.springframework.beans.factory.annotation.Value("${app.storage.s3.cog-bucket:gis-cog}")
          String cogBucket) {
    this.cogBucket = cogBucket;
  }

  /** 按数据集类型生成安全的 Mapnik XML 字符串。 */
  public String build(GisDataset dataset, GisStyleConfig style, String layerSlug) {
    if (dataset == null) {
      throw new BizException(ErrorCode.VALIDATION, "数据集不能为空");
    }
    String safeName = escapeXml(layerSlug == null ? "layer" : layerSlug);
    if ("vector".equals(dataset.getDataType())) {
      return buildVectorXml(dataset, style, safeName);
    }
    if ("raster".equals(dataset.getDataType())) {
      return buildRasterXml(dataset, style, safeName);
    }
    throw new BizException(ErrorCode.VALIDATION, "不支持的数据集类型: " + dataset.getDataType());
  }

  private String buildVectorXml(GisDataset dataset, GisStyleConfig style, String safeName) {
    String tableName = dataset.getTableName();
    if (tableName == null || !VECTOR_TABLE_PATTERN.matcher(tableName).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "非法的矢量表名");
    }
    int srid = dataset.getSrid() == null ? 4326 : dataset.getSrid();
    String fillColor = safeColor(style == null ? null : style.fillColor(), "#3B82F6");
    double fillOpacity = safeOpacity(style == null ? null : style.fillOpacity(), 0.45);
    String strokeColor = safeColor(style == null ? null : style.strokeColor(), "#1D4ED8");
    double strokeWidth = safeStrokeWidth(style == null ? null : style.strokeWidth(), 1.2);
    String labelRule = buildLabelRule(style);

    StringBuilder sb = new StringBuilder();
    sb.append("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n");
    sb.append("<Map srs=\"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1");
    sb.append(" +units=m +nadgrids=@null +wktext +no_defs\" buffer-size=\"64\">\n");
    sb.append("  <Style name=\"").append(safeName).append("\">\n");
    sb.append("    <Rule>\n");
    sb.append("      <PolygonSymbolizer fill=\"")
        .append(fillColor)
        .append("\" fill-opacity=\"")
        .append(fillOpacity)
        .append("\"/>\n");
    sb.append("      <LineSymbolizer stroke=\"")
        .append(strokeColor)
        .append("\" stroke-width=\"")
        .append(strokeWidth)
        .append("\"/>\n");
    sb.append("      <PointSymbolizer/>\n");
    sb.append(labelRule);
    sb.append("    </Rule>\n");
    sb.append("  </Style>\n");
    sb.append("  <Layer name=\"")
        .append(safeName)
        .append("\" srs=\"+init=epsg:")
        .append(srid)
        .append("\">\n");
    sb.append("    <StyleName>").append(safeName).append("</StyleName>\n");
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

  private String buildRasterXml(GisDataset dataset, GisStyleConfig style, String safeName) {
    String cogKey = ObjectStorageClient.validateRelativeKey(dataset.getCogKey());
    double opacity = safeOpacity(style == null ? null : style.fillOpacity(), 1.0);
    String safeBucket = ObjectStorageClient.validateRelativeKey(cogBucket);
    int srid = dataset.getSrid() == null ? 4326 : dataset.getSrid();

    StringBuilder sb = new StringBuilder();
    sb.append("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n");
    sb.append("<Map srs=\"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1");
    sb.append(" +units=m +nadgrids=@null +wktext +no_defs\">\n");
    sb.append("  <Style name=\"").append(safeName).append("\">\n");
    sb.append("    <Rule>\n");
    sb.append("      <RasterSymbolizer opacity=\"").append(opacity).append("\"/>\n");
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
        .append(escapeXml(cogKey))
        .append("</Parameter>\n");
    sb.append("    </Datasource>\n");
    sb.append("  </Layer>\n");
    sb.append("</Map>\n");
    return sb.toString();
  }

  private static String buildLabelRule(GisStyleConfig style) {
    if (style == null || style.labelField() == null || style.labelField().isBlank()) {
      return "";
    }
    String field = style.labelField().trim();
    if (!FIELD_PATTERN.matcher(field).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "非法的标注字段名");
    }
    String color = safeColor(style.labelColor(), "#0F172A");
    return "      <TextSymbolizer face-name=\"Noto Sans CJK SC Regular\" size=\"11\" fill=\""
        + color
        + "\" halo-fill=\"#FFFFFF\" halo-radius=\"1\">["
        + field
        + "]</TextSymbolizer>\n";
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

  private static double safeOpacity(Double opacity, double defaultValue) {
    if (opacity == null) {
      return defaultValue;
    }
    if (Double.isNaN(opacity) || opacity < 0.0 || opacity > 1.0) {
      throw new BizException(ErrorCode.VALIDATION, "透明度必须在 0 到 1 之间");
    }
    return opacity;
  }

  private static double safeStrokeWidth(Double width, double defaultValue) {
    if (width == null) {
      return defaultValue;
    }
    if (Double.isNaN(width) || width < 0.0 || width > 20.0) {
      throw new BizException(ErrorCode.VALIDATION, "描边宽度必须在 0 到 20 之间");
    }
    return width;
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

  /** 转义 XML 特殊字符，防止属性或节点注入。 */
  static String escapeXml(String value) {
    return value
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\"", "&quot;")
        .replace("'", "&apos;");
  }
}
