package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;

import com.gis.console.entity.gis.vo.ToolboxCrsInspectView;
import com.gis.console.service.gis.impl.RasterCrsInspector;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** {@link RasterCrsInspector} 单元测试。 */
class RasterCrsInspectorTest {

  @TempDir Path tempDir;

  @Test
  void shouldDetectGeographicEpsg4326FromLittleEndianGeoTiff() throws Exception {
    Path tif = tempDir.resolve("geo4326.tif");
    Files.write(tif, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, 2048, 4326, true));

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("detected");
    assertThat(view.detectedSrid()).isEqualTo(4326);
    assertThat(view.needsManualSrid()).isFalse();
    assertThat(view.files()).hasSize(1);
    assertThat(view.files().get(0).hasCrs()).isTrue();
    assertThat(view.files().get(0).hasGeoTransform()).isTrue();
    assertThat(view.files().get(0).source()).isEqualTo("geotiff");
  }

  @Test
  void shouldDetectProjectedEpsg4547FromBigEndianGeoTiff() throws Exception {
    Path tif = tempDir.resolve("proj4547.tif");
    Files.write(tif, buildClassicTiff(ByteOrder.BIG_ENDIAN, 3072, 4547, true));

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("detected");
    assertThat(view.detectedSrid()).isEqualTo(4547);
    assertThat(view.needsManualSrid()).isFalse();
    assertThat(view.files().get(0).hasCrs()).isTrue();
    assertThat(view.files().get(0).hasGeoTransform()).isTrue();
  }

  @Test
  void shouldDetectProjectedCrsFromBigTiff() throws Exception {
    Path tif = tempDir.resolve("big4547.tif");
    Files.write(tif, buildBigTiff(ByteOrder.LITTLE_ENDIAN, 3072, 4547, true));

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("detected");
    assertThat(view.detectedSrid()).isEqualTo(4547);
    assertThat(view.needsManualSrid()).isFalse();
    assertThat(view.files().get(0).hasGeoTransform()).isTrue();
  }

  @Test
  void shouldReportMissingCrsWhenOnlyTfwExists() throws Exception {
    Path tif = tempDir.resolve("plain.tif");
    Path tfw = tempDir.resolve("plain.tfw");
    Files.write(tif, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, null, null, false));
    Files.writeString(tfw, "0.5\n0.0\n0.0\n-0.5\n500000.0\n4000000.0\n");

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("missing");
    assertThat(view.needsManualSrid()).isTrue();
    assertThat(view.detectedSrid()).isNull();
    assertThat(view.files().get(0).hasCrs()).isFalse();
    assertThat(view.files().get(0).hasGeoTransform()).isTrue();
    assertThat(view.message()).contains("缺少坐标系信息");
  }

  @Test
  void shouldPreferOuterProjcsAuthorityOverNestedGeogcsInPrj() throws Exception {
    Path tif = tempDir.resolve("nested.tif");
    Path prj = tempDir.resolve("nested.prj");
    Files.write(tif, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, null, null, true));
    Files.writeString(
        prj,
        """
        PROJCS["CGCS2000 / 3-degree Gauss-Kruger CM 114E",
          GEOGCS["China Geodetic Coordinate System 2000",
            DATUM["China_2000",
              SPHEROID["CGCS2000",6378137,298.257222101]],
            AUTHORITY["EPSG","4490"]],
          PROJECTION["Transverse_Mercator"],
          AUTHORITY["EPSG","4547"]]
        """);

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("detected");
    assertThat(view.detectedSrid()).isEqualTo(4547);
    assertThat(view.files().get(0).source()).isEqualTo("prj");
    assertThat(view.needsManualSrid()).isFalse();
  }

  @Test
  void shouldReportMissingCrsAndGeoTransformWhenPlainTiffHasNoSidecars() throws Exception {
    Path tif = tempDir.resolve("bare.tif");
    Files.write(tif, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, null, null, false));

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tif));

    assertThat(view.status()).isEqualTo("missing");
    assertThat(view.needsManualSrid()).isTrue();
    assertThat(view.files().get(0).hasCrs()).isFalse();
    assertThat(view.files().get(0).hasGeoTransform()).isFalse();
    assertThat(view.message()).contains("地理定位信息");
  }

  @Test
  void shouldReportMixedWhenMultipleFilesHaveDifferentSrids() throws Exception {
    Path tifA = tempDir.resolve("a.tif");
    Path tifB = tempDir.resolve("b.tif");
    Files.write(tifA, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, 2048, 4326, true));
    Files.write(tifB, buildClassicTiff(ByteOrder.LITTLE_ENDIAN, 3072, 4547, true));

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(tifA, tifB));

    assertThat(view.status()).isEqualTo("mixed");
    assertThat(view.detectedSrid()).isNull();
    assertThat(view.needsManualSrid()).isFalse();
    assertThat(view.files()).hasSize(2);
  }

  @Test
  void shouldDetectCrsFromVrtFile() throws Exception {
    Path vrt = tempDir.resolve("mosaic.vrt");
    Files.writeString(
        vrt,
        """
        <VRTDataset rasterXSize="100" rasterYSize="100">
          <SRS dataAxisToSRSAxisMapping="1,2">EPSG:3857</SRS>
          <GeoTransform>0, 1, 0, 100, 0, -1</GeoTransform>
        </VRTDataset>
        """);

    ToolboxCrsInspectView view = RasterCrsInspector.inspect(tempDir, List.of(vrt));

    assertThat(view.status()).isEqualTo("detected");
    assertThat(view.detectedSrid()).isEqualTo(3857);
    assertThat(view.files().get(0).hasGeoTransform()).isTrue();
    assertThat(view.files().get(0).source()).isEqualTo("vrt");
  }

  private static byte[] buildClassicTiff(
      ByteOrder order, Integer geoKeyId, Integer epsgCode, boolean includeTiepoint) {
    int entryCount = (geoKeyId != null ? 1 : 0) + (includeTiepoint ? 1 : 0);
    int ifdOffset = 8;
    int ifdSize = 2 + entryCount * 12 + 4;
    int dataOffset = ifdOffset + ifdSize;

    ByteBuffer buf = ByteBuffer.allocate(dataOffset + 64).order(order);
    buf.put((byte) (order == ByteOrder.LITTLE_ENDIAN ? 'I' : 'M'));
    buf.put((byte) (order == ByteOrder.LITTLE_ENDIAN ? 'I' : 'M'));
    buf.putShort((short) 42);
    buf.putInt(ifdOffset);

    buf.position(ifdOffset);
    buf.putShort((short) entryCount);

    int nextData = dataOffset;
    if (includeTiepoint) {
      // Tag 33922 ModelTiepointTag (DOUBLE, count=6) - 仅检查 tag 存在
      buf.putShort((short) 33922);
      buf.putShort((short) 12);
      buf.putInt(6);
      buf.putInt(nextData);
      nextData += 48;
    }
    if (geoKeyId != null && epsgCode != null) {
      // Tag 34735 GeoKeyDirectoryTag (SHORT, count=8)
      int geoKeyOffset = nextData;
      buf.putShort((short) 34735);
      buf.putShort((short) 3);
      buf.putInt(8);
      buf.putInt(geoKeyOffset);

      int cur = buf.position();
      buf.position(geoKeyOffset);
      // Header: version=1, rev=1, minor=0, numKeys=1
      buf.putShort((short) 1);
      buf.putShort((short) 1);
      buf.putShort((short) 0);
      buf.putShort((short) 1);
      // Key entry: keyId, tagLocation=0, count=1, valueOffset=epsgCode
      buf.putShort((short) (int) geoKeyId);
      buf.putShort((short) 0);
      buf.putShort((short) 1);
      buf.putShort((short) (int) epsgCode);
      buf.position(cur);
    }
    buf.putInt(0); // next IFD = 0
    return buf.array();
  }

  private static byte[] buildBigTiff(
      ByteOrder order, int geoKeyId, int epsgCode, boolean includeTiepoint) {
    int entryCount = 1 + (includeTiepoint ? 1 : 0);
    long ifdOffset = 16L;
    int ifdSize = 8 + entryCount * 20 + 8;
    long dataOffset = ifdOffset + ifdSize;

    ByteBuffer buf = ByteBuffer.allocate((int) dataOffset + 64).order(order);
    buf.put((byte) (order == ByteOrder.LITTLE_ENDIAN ? 'I' : 'M'));
    buf.put((byte) (order == ByteOrder.LITTLE_ENDIAN ? 'I' : 'M'));
    buf.putShort((short) 43); // BigTIFF magic
    buf.putShort((short) 8); // offset size
    buf.putShort((short) 0); // reserved
    buf.putLong(ifdOffset);

    buf.position((int) ifdOffset);
    buf.putLong(entryCount);

    long nextData = dataOffset;
    if (includeTiepoint) {
      buf.putShort((short) 33922);
      buf.putShort((short) 12);
      buf.putLong(6);
      buf.putLong(nextData);
      nextData += 48;
    }
    long geoKeyOffset = nextData;
    buf.putShort((short) 34735);
    buf.putShort((short) 3);
    buf.putLong(8);
    buf.putLong(geoKeyOffset);

    int cur = buf.position();
    buf.position((int) geoKeyOffset);
    buf.putShort((short) 1);
    buf.putShort((short) 1);
    buf.putShort((short) 0);
    buf.putShort((short) 1);
    buf.putShort((short) geoKeyId);
    buf.putShort((short) 0);
    buf.putShort((short) 1);
    buf.putShort((short) epsgCode);
    buf.position(cur);
    buf.putLong(0);
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    out.writeBytes(buf.array());
    return out.toByteArray();
  }
}
