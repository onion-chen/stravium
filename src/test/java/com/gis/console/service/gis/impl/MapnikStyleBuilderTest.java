package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.dto.GisStyleConfig.CategorizedStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.CategoryItem;
import com.gis.console.entity.gis.dto.GisStyleConfig.GraduatedBreak;
import com.gis.console.entity.gis.dto.GisStyleConfig.GraduatedStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.LabelStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.LineStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.PointStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.PolygonStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.RasterStyle;
import com.gis.console.entity.gis.dto.GisStyleConfig.SymbolOverride;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MapnikStyleBuilderTest {

  private final MapnikStyleBuilder builder = new MapnikStyleBuilder("gis-cog");

  @Test
  void buildsVectorXmlWithPlaceholdersAndExtent() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("vector");
    dataset.setTableName("gis_data.layer_12");
    dataset.setSrid(4326);
    dataset.setBbox(new Double[] {116.1, 39.8, 116.6, 40.1});
    GisStyleConfig style = new GisStyleConfig("#FF0000", 0.5, "#000000", 2.0, "name", "#111111");

    String xml = builder.build(dataset, style, "beijing_roads");
    assertThat(xml)
        .contains("${PG_READ_HOST}")
        .contains("${PG_READ_PASSWORD}")
        .contains("<Parameter name=\"table\">gis_data.layer_12</Parameter>")
        .contains("<Parameter name=\"srid\">4326</Parameter>")
        .contains("<Parameter name=\"extent\">116.1,39.8,116.6,40.1</Parameter>")
        .contains("[name]");
  }

  @Test
  void buildsImageryXmlWithVsis3CogPath() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("imagery");
    dataset.setArtifactKey("cog/88.tif");
    dataset.setSrid(4326);

    String xml =
        builder.build(dataset, new GisStyleConfig(null, 0.8, null, null, null, null), "sat_img");
    assertThat(xml)
        .contains("<Parameter name=\"type\">gdal</Parameter>")
        .contains("<Parameter name=\"file\">/vsis3/gis-cog/cog/88.tif</Parameter>")
        .contains("opacity=\"0.8\"");
  }

  @Test
  void rejectsTerrainAndModel3dAndUnsafeInputs() {
    GisDataset terrain = new GisDataset();
    terrain.setCategory("terrain");
    assertThatThrownBy(() -> builder.build(terrain, null, "dem"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisDataset badVector = new GisDataset();
    badVector.setCategory("vector");
    badVector.setTableName("public.users; DROP TABLE gis_datasets;--");
    assertThatThrownBy(() -> builder.build(badVector, null, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisDataset goodVector = new GisDataset();
    goodVector.setCategory("vector");
    goodVector.setTableName("gis_data.layer_1");
    GisStyleConfig badColor =
        new GisStyleConfig("red\" onload=\"evil", 0.5, null, null, null, null);
    assertThatThrownBy(() -> builder.build(goodVector, badColor, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisDataset badImagery = new GisDataset();
    badImagery.setCategory("imagery");
    badImagery.setArtifactKey("../etc/passwd");
    assertThatThrownBy(() -> builder.build(badImagery, null, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void escapesXmlSpecialCharactersInLayerSlug() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("imagery");
    dataset.setArtifactKey("cog/1.tif");
    String xml = builder.build(dataset, null, "a\"<b>&c");
    assertThat(xml).contains("name=\"a&quot;&lt;b&gt;&amp;c\"");
  }

  @Test
  void buildsRichSingleSymbolVectorXmlWithCasingDashMarkersAndLabelScales() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("vector");
    dataset.setTableName("gis_data.layer_5");
    dataset.setSrid(4326);

    GisStyleConfig style =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "single",
            new PointStyle("star", 14.0, "#F59E0B", 0.95, "#FFFFFF", 1.5, 1.0, true),
            new LineStyle("#DC2626", 3.0, 0.9, "dash", "round", "round", true, "#FFFFFF", 1.5),
            new PolygonStyle("#10B981", 0.35, "#047857", 1.5, 0.9, "dot"),
            new LabelStyle(
                true, "name", "#111827", 1.0, 13.0, "#FFFFFF", 2.0, "line", 2.0, -3.0, false, 15.0,
                6, 16),
            null,
            null,
            null);

    String xml = builder.build(dataset, style, "roads");
    assertThat(xml)
        .contains("<Style name=\"roads_polygon\" filter-mode=\"first\">")
        .contains("<Style name=\"roads_line\" filter-mode=\"first\">")
        .contains("<Style name=\"roads_point\" filter-mode=\"first\">")
        .contains("<Style name=\"roads_label\">")
        .contains("stroke-dasharray=\"2,3\"")
        .contains("stroke-dasharray=\"6,4\"")
        .contains("stroke-width=\"6\"")
        .contains("file=\"markers/star.svg\"")
        .contains("placement=\"line\"")
        .contains("halo-radius=\"2.0\"")
        .contains("<MaxScaleDenominator>")
        .contains("<MinScaleDenominator>")
        .contains("[name]");

    Map<String, String> assets = builder.requiredMarkerAssets(style);
    assertThat(assets).containsKey("markers/star.svg");
    assertThat(assets.get("markers/star.svg"))
        .contains("<svg xmlns=\"http://www.w3.org/2000/svg\"")
        .doesNotContain("<script");
  }

  @Test
  void buildsCircleMarkerUsingNativeEllipseWithoutSvgAsset() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("vector");
    dataset.setTableName("gis_data.layer_9");
    GisStyleConfig style =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "single",
            new PointStyle("circle", 10.0, "#2563EB", 0.9, "#FFFFFF", 1.5, 1.0, true),
            null,
            null,
            null,
            null,
            null,
            null);

    String xml = builder.build(dataset, style, "pois");
    assertThat(xml).contains("marker-type=\"ellipse\"");
    assertThat(builder.requiredMarkerAssets(style)).isEmpty();
  }

  @Test
  void buildsCategorizedRulesWithEscapingAndOtherFallback() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("vector");
    dataset.setTableName("gis_data.layer_7");
    GisStyleConfig style =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "categorized",
            null,
            null,
            null,
            null,
            new CategorizedStyle(
                "land_type",
                List.of(
                    new CategoryItem(
                        "park's",
                        "公园",
                        new SymbolOverride("#22C55E", 0.6, null, null, null, null, null, "square")),
                    new CategoryItem(
                        2,
                        "水域",
                        new SymbolOverride("#3B82F6", 0.7, null, null, null, null, null, null)),
                    new CategoryItem(
                        true,
                        "重点",
                        new SymbolOverride("#EF4444", 0.8, null, null, null, null, null, null))),
                true,
                "其他",
                new SymbolOverride("#94A3B8", 0.3, null, null, null, null, null, null)),
            null,
            null);

    String xml = builder.build(dataset, style, "landuse");
    assertThat(xml)
        .contains("[land_type] = &apos;park\\&apos;s&apos;")
        .contains("[land_type] = 2")
        .contains("[land_type] = true")
        .contains("#94A3B8");
    assertThat(builder.requiredMarkerAssets(style)).containsKey("markers/square.svg");
  }

  @Test
  void buildsGraduatedRangeRulesWithOpenAndClosedBounds() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("vector");
    dataset.setTableName("gis_data.layer_8");
    GisStyleConfig style =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "graduated",
            null,
            null,
            null,
            null,
            null,
            new GraduatedStyle(
                "population",
                "equal_interval",
                "blues",
                List.of(
                    new GraduatedBreak(
                        null,
                        100.0,
                        "低",
                        new SymbolOverride("#DBEAFE", 0.6, null, null, null, null, null, null)),
                    new GraduatedBreak(
                        100.0,
                        500.0,
                        "中",
                        new SymbolOverride("#60A5FA", 0.7, null, null, null, null, null, null)),
                    new GraduatedBreak(
                        500.0,
                        1000.0,
                        "高",
                        new SymbolOverride("#1D4ED8", 0.8, null, null, null, null, null, null))),
                true,
                "其他",
                null),
            null);

    String xml = builder.build(dataset, style, "pop");
    assertThat(xml)
        .contains("[population] &lt; 100")
        .contains("[population] &gt;= 100 and [population] &lt; 500")
        .contains("[population] &gt;= 500 and [population] &lt;= 1000");
  }

  @Test
  void buildsImageryRasterScalingAndFallsBackToLegacyOpacity() {
    GisDataset dataset = new GisDataset();
    dataset.setCategory("imagery");
    dataset.setArtifactKey("cog/99.tif");
    GisStyleConfig style =
        new GisStyleConfig(
            null,
            0.5,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            new RasterStyle(0.75, "lanczos"));

    String xml = builder.build(dataset, style, "sat");
    assertThat(xml).contains("opacity=\"0.75\"").contains("scaling=\"lanczos\"");
  }

  @Test
  void rejectsInvalidExtendedStyleParameters() {
    GisStyleConfig badZoomRange =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "single",
            null,
            null,
            null,
            new LabelStyle(
                true, "name", "#000000", 1.0, 12.0, "#FFFFFF", 1.0, "point", 0.0, 0.0, false, 10.0,
                14, 10),
            null,
            null,
            null);
    assertThatThrownBy(() -> builder.validateVectorStyle(badZoomRange))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisStyleConfig badBreak =
        new GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "graduated",
            null,
            null,
            null,
            null,
            null,
            new GraduatedStyle(
                "val",
                "manual",
                null,
                List.of(new GraduatedBreak(100.0, 50.0, "bad", null)),
                false,
                null,
                null),
            null);
    assertThatThrownBy(() -> builder.validateVectorStyle(badBreak))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }
}
