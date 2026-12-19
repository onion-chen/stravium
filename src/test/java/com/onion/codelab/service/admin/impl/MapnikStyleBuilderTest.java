package com.onion.codelab.service.admin.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.dto.GisStyleConfig;
import org.junit.jupiter.api.Test;

class MapnikStyleBuilderTest {

  private final MapnikStyleBuilder builder = new MapnikStyleBuilder("gis-cog");

  @Test
  void buildsVectorXmlWithPlaceholdersAndExtent() {
    GisDataset dataset = new GisDataset();
    dataset.setDataType("vector");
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
  void buildsRasterXmlWithVsis3CogPath() {
    GisDataset dataset = new GisDataset();
    dataset.setDataType("raster");
    dataset.setCogKey("cog/88.tif");
    dataset.setSrid(4326);

    String xml =
        builder.build(dataset, new GisStyleConfig(null, 0.8, null, null, null, null), "dem");
    assertThat(xml)
        .contains("<Parameter name=\"type\">gdal</Parameter>")
        .contains("<Parameter name=\"file\">/vsis3/gis-cog/cog/88.tif</Parameter>")
        .contains("opacity=\"0.8\"");
  }

  @Test
  void rejectsUnsafeTableNameAndColorAndTraversalKey() {
    GisDataset badVector = new GisDataset();
    badVector.setDataType("vector");
    badVector.setTableName("public.users; DROP TABLE posts;--");
    assertThatThrownBy(() -> builder.build(badVector, null, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisDataset goodVector = new GisDataset();
    goodVector.setDataType("vector");
    goodVector.setTableName("gis_data.layer_1");
    GisStyleConfig badColor =
        new GisStyleConfig("red\" onload=\"evil", 0.5, null, null, null, null);
    assertThatThrownBy(() -> builder.build(goodVector, badColor, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisDataset badRaster = new GisDataset();
    badRaster.setDataType("raster");
    badRaster.setCogKey("../etc/passwd");
    assertThatThrownBy(() -> builder.build(badRaster, null, "x"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void escapesXmlSpecialCharactersInLayerSlug() {
    GisDataset dataset = new GisDataset();
    dataset.setDataType("raster");
    dataset.setCogKey("cog/1.tif");
    String xml = builder.build(dataset, null, "a\"<b>&c");
    assertThat(xml).contains("name=\"a&quot;&lt;b&gt;&amp;c\"");
  }
}
