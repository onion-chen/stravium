package com.gis.console.service.gis.impl;

import com.gis.console.entity.gis.vo.ToolboxCrsInspectView;
import com.gis.console.entity.gis.vo.ToolboxCrsInspectView.FileCrsResult;
import com.gis.console.service.gis.CrsCatalog;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/**
 * 纯 Java 影像原始坐标系探测器。
 *
 * <p>仅读取 TIFF/BigTIFF 文件头 IFD0、附属 {@code .prj}/{@code .aux.xml}/worldfile 及 {@code .vrt} 文本，
 * 零外部进程依赖，用于在影像切片提交前自动识别原始坐标系或提示用户手动指定。
 */
public final class RasterCrsInspector {

  private static final int MAX_FILES = 64;
  private static final int MAX_SCAN_DEPTH = 2;
  private static final long MAX_SIDE_CAR_BYTES = 64L * 1024L;
  private static final long MAX_VRT_BYTES = 512L * 1024L;
  private static final int MAX_TAG_ARRAY_BYTES = 256 * 1024;
  private static final int MAX_IFD_ENTRIES = 4096;

  private static final int TIFF_MAGIC_CLASSIC = 42;
  private static final int TIFF_MAGIC_BIGTIFF = 43;

  private static final int TIFF_TYPE_ASCII = 2;
  private static final int TIFF_TYPE_SHORT = 3;

  private static final int TAG_MODEL_PIXEL_SCALE = 33550;
  private static final int TAG_MODEL_TIEPOINT = 33922;
  private static final int TAG_MODEL_TRANSFORMATION = 34264;
  private static final int TAG_GEO_KEY_DIRECTORY = 34735;
  private static final int TAG_GEO_ASCII_PARAMS = 34737;

  private static final int GEO_KEY_GT_MODEL_TYPE = 1024;
  private static final int GEO_KEY_GT_CITATION = 1026;
  private static final int GEO_KEY_GEOGRAPHIC_TYPE = 2048;
  private static final int GEO_KEY_GEOG_CITATION = 2049;
  private static final int GEO_KEY_PROJECTED_CS_TYPE = 3072;
  private static final int GEO_KEY_PCS_CITATION = 3073;
  private static final int GEO_KEY_PROJECTION = 3074;
  private static final int GEO_KEY_PROJ_COORD_TRANS = 3075;
  private static final int USER_DEFINED_GEO_KEY = 32767;

  private static final Set<String> RASTER_EXTENSIONS = Set.of("tif", "tiff", "img", "jp2", "vrt");

  private static final Pattern SRS_XML_PATTERN =
      Pattern.compile("<SRS[^>]*>(.*?)</SRS>", Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
  private static final Pattern GEO_TRANSFORM_XML_PATTERN =
      Pattern.compile(
          "<GeoTransform[^>]*>(.*?)</GeoTransform>", Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
  private static final Pattern AUTHORITY_EPSG_PATTERN =
      Pattern.compile(
          "AUTHORITY\\s*\\[\\s*\"EPSG\"\\s*,\\s*\"(\\d{4,6})\"\\s*\\]", Pattern.CASE_INSENSITIVE);
  private static final Pattern ID_EPSG_PATTERN =
      Pattern.compile("ID\\s*\\[\\s*\"EPSG\"\\s*,\\s*(\\d{4,6})\\s*\\]", Pattern.CASE_INSENSITIVE);
  private static final Pattern EPSG_CODE_PATTERN =
      Pattern.compile("\\bEPSG\\s*:\\s*(\\d{4,6})\\b", Pattern.CASE_INSENSITIVE);
  private static final Pattern WKT_ROOT_PATTERN =
      Pattern.compile(
          "^\\s*(PROJCS|GEOGCS|PROJCRS|GEOGCRS|COMPD_CS|COMPOUNDCRS)\\s*\\[\\s*\"([^\"]+)\"",
          Pattern.CASE_INSENSITIVE);

  private RasterCrsInspector() {}

  /** 探测给定影像文件或目录列表的原始坐标系并返回汇总结果。 */
  public static ToolboxCrsInspectView inspect(Path dataDir, List<Path> resolvedInputs) {
    List<Path> candidates = collectCandidates(resolvedInputs);
    if (candidates.isEmpty()) {
      return new ToolboxCrsInspectView("missing", null, null, false, "所选路径中未找到支持的影像文件", List.of());
    }

    List<FileCrsResult> results = new ArrayList<>(candidates.size());
    for (Path file : candidates) {
      String relPath = dataDir.relativize(file).toString().replace('\\', '/');
      results.add(inspectSingle(file, relPath));
    }

    return summarize(results);
  }

  private static List<Path> collectCandidates(List<Path> resolvedInputs) {
    Set<Path> seen = new LinkedHashSet<>();
    for (Path input : resolvedInputs) {
      if (seen.size() >= MAX_FILES) {
        break;
      }
      if (input == null || !Files.exists(input, LinkOption.NOFOLLOW_LINKS)) {
        continue;
      }
      if (Files.isDirectory(input, LinkOption.NOFOLLOW_LINKS)) {
        scanDirectory(input, 0, seen);
      } else if (Files.isRegularFile(input, LinkOption.NOFOLLOW_LINKS)
          && isSupportedRaster(input)) {
        seen.add(input);
      }
    }
    return new ArrayList<>(seen);
  }

  private static void scanDirectory(Path dir, int depth, Set<Path> seen) {
    if (depth > MAX_SCAN_DEPTH || seen.size() >= MAX_FILES) {
      return;
    }
    List<Path> entries;
    try (Stream<Path> stream = Files.list(dir)) {
      entries =
          stream
              .sorted(
                  Comparator.comparing(p -> p.getFileName().toString().toLowerCase(Locale.ROOT)))
              .toList();
    } catch (IOException ex) {
      return;
    }
    for (Path entry : entries) {
      if (seen.size() >= MAX_FILES) {
        return;
      }
      if (Files.isSymbolicLink(entry)) {
        continue;
      }
      if (Files.isDirectory(entry, LinkOption.NOFOLLOW_LINKS)) {
        scanDirectory(entry, depth + 1, seen);
      } else if (Files.isRegularFile(entry, LinkOption.NOFOLLOW_LINKS)
          && isSupportedRaster(entry)) {
        seen.add(entry);
      }
    }
  }

  private static boolean isSupportedRaster(Path file) {
    String ext = extensionOf(file.getFileName().toString());
    return RASTER_EXTENSIONS.contains(ext);
  }

  private static FileCrsResult inspectSingle(Path file, String relativePath) {
    String ext = extensionOf(file.getFileName().toString());
    if ("tif".equals(ext) || "tiff".equals(ext)) {
      return inspectTiff(file, relativePath);
    }
    if ("vrt".equals(ext)) {
      return inspectVrt(file, relativePath);
    }
    // .img / .jp2：先查附属文件，未提供则标记 unsupported，避免误判内嵌坐标系
    SidecarInfo sidecar = readSidecars(file);
    if (sidecar.hasCrs) {
      return new FileCrsResult(
          relativePath,
          true,
          sidecar.srid,
          sidecar.crsName,
          sidecar.hasGeoTransform,
          sidecar.source);
    }
    return new FileCrsResult(
        relativePath, false, null, null, sidecar.hasGeoTransform, "unsupported");
  }

  private static FileCrsResult inspectTiff(Path file, String relativePath) {
    TiffInfo tiff = readTiffHeader(file);
    SidecarInfo sidecar = readSidecars(file);

    boolean hasGeoTransform = tiff.hasGeoTransform || sidecar.hasGeoTransform;
    boolean hasCrs = tiff.hasCrs;
    Integer srid = tiff.srid;
    String crsName = tiff.crsName;
    String source = "none";

    if (srid != null) {
      source = "geotiff";
      if (crsName == null) {
        crsName = CrsCatalog.resolveDisplayName(srid);
      }
    } else if (tiff.hasCrs) {
      source = "geotiff";
      if (sidecar.srid != null) {
        srid = sidecar.srid;
        crsName = CrsCatalog.resolveDisplayName(srid);
        source = sidecar.source;
      }
    } else if (sidecar.hasCrs) {
      hasCrs = true;
      srid = sidecar.srid;
      crsName = sidecar.crsName;
      source = sidecar.source;
    }

    return new FileCrsResult(relativePath, hasCrs, srid, crsName, hasGeoTransform, source);
  }

  private static FileCrsResult inspectVrt(Path file, String relativePath) {
    String text = readTextLimited(file, MAX_VRT_BYTES);
    if (text == null) {
      return new FileCrsResult(relativePath, false, null, null, false, "none");
    }
    boolean hasGeoTransform = false;
    Matcher gtMatcher = GEO_TRANSFORM_XML_PATTERN.matcher(text);
    if (gtMatcher.find() && !gtMatcher.group(1).trim().isEmpty()) {
      hasGeoTransform = true;
    }
    Matcher srsMatcher = SRS_XML_PATTERN.matcher(text);
    if (srsMatcher.find()) {
      String srsText = srsMatcher.group(1).trim();
      if (!srsText.isEmpty()) {
        ParsedWkt parsed = parseWktOrEpsg(srsText);
        if (parsed.hasCrs) {
          return new FileCrsResult(
              relativePath, true, parsed.srid, parsed.crsName, hasGeoTransform, "vrt");
        }
      }
    }
    SidecarInfo sidecar = readSidecars(file);
    return new FileCrsResult(
        relativePath,
        sidecar.hasCrs,
        sidecar.srid,
        sidecar.crsName,
        hasGeoTransform || sidecar.hasGeoTransform,
        sidecar.hasCrs ? sidecar.source : "none");
  }

  private static ToolboxCrsInspectView summarize(List<FileCrsResult> results) {
    boolean anyUnsupported = results.stream().anyMatch(r -> "unsupported".equals(r.source()));
    boolean allUnsupported = results.stream().allMatch(r -> "unsupported".equals(r.source()));
    if (allUnsupported) {
      return new ToolboxCrsInspectView(
          "unsupported",
          null,
          null,
          false,
          "当前格式暂不支持预读取坐标系，提交后会自动识别；如确认缺少坐标文件，可手动指定原始坐标系。",
          results);
    }

    boolean anyMissingCrs =
        results.stream().anyMatch(r -> !"unsupported".equals(r.source()) && !r.hasCrs());
    boolean anyMissingGeoTransform =
        results.stream().anyMatch(r -> !"unsupported".equals(r.source()) && !r.hasGeoTransform());

    if (anyMissingCrs) {
      String message =
          anyMissingGeoTransform
              ? "检测到部分影像缺少坐标系及地理定位信息，请手动指定原始坐标系；如影像未做地理配准，需先配准后再切片。"
              : "检测到影像缺少坐标系信息，请手动选择或输入原始坐标系，以便准确转换为 4326 或 3857 切片。";
      return new ToolboxCrsInspectView("missing", null, null, true, message, results);
    }

    Set<Integer> distinctSrids = new LinkedHashSet<>();
    String firstCustomName = null;
    for (FileCrsResult r : results) {
      if ("unsupported".equals(r.source())) {
        continue;
      }
      if (r.srid() != null) {
        distinctSrids.add(r.srid());
      } else if (firstCustomName == null && r.crsName() != null) {
        firstCustomName = r.crsName();
      }
    }

    if (distinctSrids.size() > 1) {
      return new ToolboxCrsInspectView(
          "mixed", null, null, false, "所选多幅影像的原始坐标系不一致，建议确认坐标系一致后再合并切片。", results);
    }

    if (distinctSrids.size() == 1) {
      Integer srid = distinctSrids.iterator().next();
      String name = CrsCatalog.resolveDisplayName(srid);
      String msg =
          anyUnsupported ? "已自动识别部分影像的原始坐标系：" + name + "；其余格式提交后会自动识别。" : "已自动识别原始坐标系：" + name;
      return new ToolboxCrsInspectView("detected", srid, name, false, msg, results);
    }

    return new ToolboxCrsInspectView(
        "detected", null, firstCustomName, false, "已检测到影像自带自定义坐标系，切片时将自动读取。", results);
  }

  /* ---------------------------------------------------------------------- */
  /* TIFF / BigTIFF 文件头解析                                              */
  /* ---------------------------------------------------------------------- */

  private static TiffInfo readTiffHeader(Path file) {
    try (FileChannel channel = FileChannel.open(file, StandardOpenOption.READ)) {
      long fileSize = channel.size();
      if (fileSize < 8) {
        return TiffInfo.EMPTY;
      }
      ByteBuffer header = ByteBuffer.allocate(16);
      int read = readAt(channel, 0, header, (int) Math.min(16, fileSize));
      if (read < 8) {
        return TiffInfo.EMPTY;
      }

      int b0 = header.get(0) & 0xFF;
      int b1 = header.get(1) & 0xFF;
      ByteOrder order;
      if (b0 == 'I' && b1 == 'I') {
        order = ByteOrder.LITTLE_ENDIAN;
      } else if (b0 == 'M' && b1 == 'M') {
        order = ByteOrder.BIG_ENDIAN;
      } else {
        return TiffInfo.EMPTY;
      }
      header.order(order);

      int magic = header.getShort(2) & 0xFFFF;
      if (magic == TIFF_MAGIC_CLASSIC) {
        long ifdOffset = Integer.toUnsignedLong(header.getInt(4));
        return parseClassicIfd(channel, fileSize, order, ifdOffset);
      } else if (magic == TIFF_MAGIC_BIGTIFF && read >= 16) {
        int offsetSize = header.getShort(4) & 0xFFFF;
        int reserved = header.getShort(6) & 0xFFFF;
        if (offsetSize != 8 || reserved != 0) {
          return TiffInfo.EMPTY;
        }
        long ifdOffset = header.getLong(8);
        return parseBigTiffIfd(channel, fileSize, order, ifdOffset);
      }
      return TiffInfo.EMPTY;
    } catch (IOException | IllegalArgumentException ex) {
      return TiffInfo.EMPTY;
    }
  }

  private static TiffInfo parseClassicIfd(
      FileChannel channel, long fileSize, ByteOrder order, long ifdOffset) throws IOException {
    if (ifdOffset <= 0 || ifdOffset + 2 > fileSize) {
      return TiffInfo.EMPTY;
    }
    ByteBuffer countBuf = ByteBuffer.allocate(2).order(order);
    if (readAt(channel, ifdOffset, countBuf, 2) < 2) {
      return TiffInfo.EMPTY;
    }
    int entryCount = countBuf.getShort(0) & 0xFFFF;
    if (entryCount > MAX_IFD_ENTRIES) {
      entryCount = MAX_IFD_ENTRIES;
    }
    long tableBytes = entryCount * 12L;
    if (ifdOffset + 2 + tableBytes > fileSize) {
      return TiffInfo.EMPTY;
    }
    ByteBuffer table = ByteBuffer.allocate((int) tableBytes).order(order);
    if (readAt(channel, ifdOffset + 2, table, (int) tableBytes) < tableBytes) {
      return TiffInfo.EMPTY;
    }

    boolean hasGeoTransform = false;
    int[] geoKeys = null;
    String geoAscii = null;

    for (int i = 0; i < entryCount; i++) {
      int base = i * 12;
      int tag = table.getShort(base) & 0xFFFF;
      int type = table.getShort(base + 2) & 0xFFFF;
      long count = Integer.toUnsignedLong(table.getInt(base + 4));
      if (tag == TAG_MODEL_PIXEL_SCALE
          || tag == TAG_MODEL_TIEPOINT
          || tag == TAG_MODEL_TRANSFORMATION) {
        hasGeoTransform = true;
      } else if (tag == TAG_GEO_KEY_DIRECTORY && type == TIFF_TYPE_SHORT && count >= 4) {
        long byteLen = count * 2L;
        if (byteLen <= MAX_TAG_ARRAY_BYTES) {
          byte[] data;
          if (byteLen <= 4) {
            data = new byte[(int) byteLen];
            for (int k = 0; k < data.length; k++) {
              data[k] = table.get(base + 8 + k);
            }
          } else {
            long offset = Integer.toUnsignedLong(table.getInt(base + 8));
            data = readBytes(channel, fileSize, offset, (int) byteLen);
          }
          if (data != null) {
            geoKeys = bytesToUShortArray(data, order);
          }
        }
      } else if (tag == TAG_GEO_ASCII_PARAMS && type == TIFF_TYPE_ASCII && count > 0) {
        if (count <= MAX_TAG_ARRAY_BYTES) {
          byte[] data;
          if (count <= 4) {
            data = new byte[(int) count];
            for (int k = 0; k < data.length; k++) {
              data[k] = table.get(base + 8 + k);
            }
          } else {
            long offset = Integer.toUnsignedLong(table.getInt(base + 8));
            data = readBytes(channel, fileSize, offset, (int) count);
          }
          if (data != null) {
            geoAscii = new String(data, StandardCharsets.US_ASCII);
          }
        }
      }
    }

    return buildTiffInfo(geoKeys, geoAscii, hasGeoTransform);
  }

  private static TiffInfo parseBigTiffIfd(
      FileChannel channel, long fileSize, ByteOrder order, long ifdOffset) throws IOException {
    if (ifdOffset <= 0 || ifdOffset + 8 > fileSize) {
      return TiffInfo.EMPTY;
    }
    ByteBuffer countBuf = ByteBuffer.allocate(8).order(order);
    if (readAt(channel, ifdOffset, countBuf, 8) < 8) {
      return TiffInfo.EMPTY;
    }
    long rawCount = countBuf.getLong(0);
    if (rawCount < 0) {
      return TiffInfo.EMPTY;
    }
    int entryCount = (int) Math.min(rawCount, MAX_IFD_ENTRIES);
    long tableBytes = entryCount * 20L;
    if (ifdOffset + 8 + tableBytes > fileSize) {
      return TiffInfo.EMPTY;
    }
    ByteBuffer table = ByteBuffer.allocate((int) tableBytes).order(order);
    if (readAt(channel, ifdOffset + 8, table, (int) tableBytes) < tableBytes) {
      return TiffInfo.EMPTY;
    }

    boolean hasGeoTransform = false;
    int[] geoKeys = null;
    String geoAscii = null;

    for (int i = 0; i < entryCount; i++) {
      int base = i * 20;
      int tag = table.getShort(base) & 0xFFFF;
      int type = table.getShort(base + 2) & 0xFFFF;
      long count = table.getLong(base + 4);
      if (count < 0) {
        continue;
      }
      if (tag == TAG_MODEL_PIXEL_SCALE
          || tag == TAG_MODEL_TIEPOINT
          || tag == TAG_MODEL_TRANSFORMATION) {
        hasGeoTransform = true;
      } else if (tag == TAG_GEO_KEY_DIRECTORY && type == TIFF_TYPE_SHORT && count >= 4) {
        long byteLen = count * 2L;
        if (byteLen <= MAX_TAG_ARRAY_BYTES) {
          byte[] data;
          if (byteLen <= 8) {
            data = new byte[(int) byteLen];
            for (int k = 0; k < data.length; k++) {
              data[k] = table.get(base + 12 + k);
            }
          } else {
            long offset = table.getLong(base + 12);
            data = readBytes(channel, fileSize, offset, (int) byteLen);
          }
          if (data != null) {
            geoKeys = bytesToUShortArray(data, order);
          }
        }
      } else if (tag == TAG_GEO_ASCII_PARAMS && type == TIFF_TYPE_ASCII && count > 0) {
        if (count <= MAX_TAG_ARRAY_BYTES) {
          byte[] data;
          if (count <= 8) {
            data = new byte[(int) count];
            for (int k = 0; k < data.length; k++) {
              data[k] = table.get(base + 12 + k);
            }
          } else {
            long offset = table.getLong(base + 12);
            data = readBytes(channel, fileSize, offset, (int) count);
          }
          if (data != null) {
            geoAscii = new String(data, StandardCharsets.US_ASCII);
          }
        }
      }
    }

    return buildTiffInfo(geoKeys, geoAscii, hasGeoTransform);
  }

  private static TiffInfo buildTiffInfo(int[] geoKeys, String geoAscii, boolean hasGeoTransform) {
    if (geoKeys == null || geoKeys.length < 4) {
      return new TiffInfo(false, null, null, hasGeoTransform);
    }
    int numKeys = geoKeys[3];
    Integer projectedCs = null;
    Integer geographicType = null;
    boolean hasCustomProjection = false;
    String pcsCitation = null;
    String geogCitation = null;
    String gtCitation = null;

    for (int i = 0; i < numKeys; i++) {
      int idx = 4 + i * 4;
      if (idx + 3 >= geoKeys.length) {
        break;
      }
      int keyId = geoKeys[idx];
      int tagLocation = geoKeys[idx + 1];
      int count = geoKeys[idx + 2];
      int valueOffset = geoKeys[idx + 3];

      if (tagLocation == 0) {
        if (keyId == GEO_KEY_PROJECTED_CS_TYPE) {
          projectedCs = valueOffset;
        } else if (keyId == GEO_KEY_GEOGRAPHIC_TYPE) {
          geographicType = valueOffset;
        } else if (keyId == GEO_KEY_PROJECTION || keyId == GEO_KEY_PROJ_COORD_TRANS) {
          hasCustomProjection = true;
        } else if (keyId == GEO_KEY_GT_MODEL_TYPE
            && valueOffset > 0
            && valueOffset != USER_DEFINED_GEO_KEY) {
          // 仅记录 ModelType 不能单独作为 CRS 完整证据，需结合其他键
        }
      } else if (tagLocation == TAG_GEO_ASCII_PARAMS && geoAscii != null) {
        String text = sliceGeoAscii(geoAscii, valueOffset, count);
        if (keyId == GEO_KEY_PCS_CITATION) {
          pcsCitation = text;
        } else if (keyId == GEO_KEY_GEOG_CITATION) {
          geogCitation = text;
        } else if (keyId == GEO_KEY_GT_CITATION) {
          gtCitation = text;
        }
      }
    }

    Integer srid = null;
    boolean hasCrs = false;
    if (projectedCs != null && projectedCs > 0) {
      hasCrs = true;
      if (projectedCs < USER_DEFINED_GEO_KEY) {
        srid = projectedCs;
      }
    }
    if (srid == null && geographicType != null && geographicType > 0) {
      hasCrs = true;
      if (geographicType < USER_DEFINED_GEO_KEY) {
        srid = geographicType;
      }
    }
    if (hasCustomProjection) {
      hasCrs = true;
    }

    String crsName =
        srid != null
            ? CrsCatalog.resolveDisplayName(srid)
            : firstNonBlank(pcsCitation, geogCitation, gtCitation);
    return new TiffInfo(hasCrs, srid, crsName, hasGeoTransform);
  }

  private static String sliceGeoAscii(String geoAscii, int offset, int count) {
    if (offset < 0 || count <= 0 || offset >= geoAscii.length()) {
      return null;
    }
    int end = Math.min(geoAscii.length(), offset + count);
    String slice = geoAscii.substring(offset, end);
    slice = slice.replace('|', ' ').replace('\0', ' ').trim();
    return slice.isEmpty() ? null : slice;
  }

  private static int[] bytesToUShortArray(byte[] data, ByteOrder order) {
    int count = data.length / 2;
    int[] result = new int[count];
    ByteBuffer buf = ByteBuffer.wrap(data).order(order);
    for (int i = 0; i < count; i++) {
      result[i] = buf.getShort(i * 2) & 0xFFFF;
    }
    return result;
  }

  private static byte[] readBytes(FileChannel channel, long fileSize, long offset, int length)
      throws IOException {
    if (offset < 0 || length < 0 || offset + length > fileSize) {
      return null;
    }
    ByteBuffer buf = ByteBuffer.allocate(length);
    int read = readAt(channel, offset, buf, length);
    return read == length ? buf.array() : null;
  }

  private static int readAt(FileChannel channel, long position, ByteBuffer dst, int targetBytes)
      throws IOException {
    int total = 0;
    dst.clear();
    dst.limit(targetBytes);
    while (total < targetBytes) {
      int n = channel.read(dst, position + total);
      if (n <= 0) {
        break;
      }
      total += n;
    }
    dst.flip();
    return total;
  }

  /* ---------------------------------------------------------------------- */
  /* 附属文件（.prj / .aux.xml / worldfile）与 WKT 解析                     */
  /* ---------------------------------------------------------------------- */

  private static SidecarInfo readSidecars(Path file) {
    Path parent = file.getParent();
    if (parent == null) {
      return SidecarInfo.EMPTY;
    }
    String fileName = file.getFileName().toString();
    String stem = stripExtension(fileName);

    boolean hasGeoTransform = hasWorldFile(parent, fileName, stem);

    // .prj（<stem>.prj 或 <filename>.prj）
    for (String prjName : List.of(stem + ".prj", fileName + ".prj")) {
      Path prj = resolveSiblingCaseInsensitive(parent, prjName);
      if (prj != null) {
        String text = readTextLimited(prj, MAX_SIDE_CAR_BYTES);
        if (text != null && !text.isBlank()) {
          ParsedWkt parsed = parseWktOrEpsg(text);
          if (parsed.hasCrs) {
            return new SidecarInfo(true, parsed.srid, parsed.crsName, hasGeoTransform, "prj");
          }
        }
      }
    }

    // .aux.xml（<filename>.aux.xml）
    Path auxXml = resolveSiblingCaseInsensitive(parent, fileName + ".aux.xml");
    if (auxXml != null) {
      String text = readTextLimited(auxXml, MAX_SIDE_CAR_BYTES);
      if (text != null && !text.isBlank()) {
        if (!hasGeoTransform) {
          Matcher gtMatcher = GEO_TRANSFORM_XML_PATTERN.matcher(text);
          if (gtMatcher.find() && !gtMatcher.group(1).trim().isEmpty()) {
            hasGeoTransform = true;
          }
        }
        Matcher srsMatcher = SRS_XML_PATTERN.matcher(text);
        if (srsMatcher.find()) {
          String srsText = srsMatcher.group(1).trim();
          if (!srsText.isEmpty()) {
            ParsedWkt parsed = parseWktOrEpsg(srsText);
            if (parsed.hasCrs) {
              return new SidecarInfo(true, parsed.srid, parsed.crsName, hasGeoTransform, "aux_xml");
            }
          }
        }
      }
    }

    return new SidecarInfo(false, null, null, hasGeoTransform, "none");
  }

  private static boolean hasWorldFile(Path parent, String fileName, String stem) {
    List<String> candidates =
        List.of(
            stem + ".tfw",
            stem + ".tifw",
            stem + ".tiffw",
            stem + ".wld",
            fileName + ".wld",
            stem + ".jgw",
            stem + ".jpw",
            stem + ".j2w");
    for (String name : candidates) {
      Path candidate = resolveSiblingCaseInsensitive(parent, name);
      if (candidate != null) {
        try {
          if (Files.size(candidate) > 0) {
            return true;
          }
        } catch (IOException ignored) {
          // 忽略单个附属文件读取异常
        }
      }
    }
    return false;
  }

  private static Path resolveSiblingCaseInsensitive(Path parent, String name) {
    Path direct = parent.resolve(name);
    if (Files.isRegularFile(direct, LinkOption.NOFOLLOW_LINKS)) {
      return direct;
    }
    String lowerName = name.toLowerCase(Locale.ROOT);
    try (Stream<Path> stream = Files.list(parent)) {
      return stream
          .filter(p ->
              Files.isRegularFile(p, LinkOption.NOFOLLOW_LINKS)
                  && p.getFileName().toString().toLowerCase(Locale.ROOT).equals(lowerName))
          .findFirst()
          .orElse(null);
    } catch (IOException ex) {
      return null;
    }
  }

  private static String readTextLimited(Path file, long maxBytes) {
    try {
      long size = Files.size(file);
      if (size <= 0 || size > maxBytes) {
        return null;
      }
      byte[] bytes = Files.readAllBytes(file);
      return new String(bytes, StandardCharsets.UTF_8);
    } catch (IOException ex) {
      return null;
    }
  }

  static ParsedWkt parseWktOrEpsg(String raw) {
    if (raw == null || raw.isBlank()) {
      return ParsedWkt.EMPTY;
    }
    String text = raw.trim();

    // 优先匹配顶层（方括号嵌套深度 = 1）的 AUTHORITY["EPSG","xxxx"] 或 ID["EPSG",xxxx]
    Integer topLevelEpsg = findTopLevelEpsg(text, AUTHORITY_EPSG_PATTERN);
    if (topLevelEpsg == null) {
      topLevelEpsg = findTopLevelEpsg(text, ID_EPSG_PATTERN);
    }
    if (topLevelEpsg != null) {
      return new ParsedWkt(true, topLevelEpsg, CrsCatalog.resolveDisplayName(topLevelEpsg));
    }

    // 兼容直接写成 EPSG:4326 的 SRS 文本
    Matcher epsgMatcher = EPSG_CODE_PATTERN.matcher(text);
    if (epsgMatcher.find()) {
      int code = Integer.parseInt(epsgMatcher.group(1));
      if (isValidEpsgRange(code)) {
        return new ParsedWkt(true, code, CrsCatalog.resolveDisplayName(code));
      }
    }

    // 存在 WKT 根节点但没有标准 EPSG 编号
    Matcher rootMatcher = WKT_ROOT_PATTERN.matcher(text);
    if (rootMatcher.find()) {
      return new ParsedWkt(true, null, rootMatcher.group(2).trim());
    }

    return ParsedWkt.EMPTY;
  }

  private static Integer findTopLevelEpsg(String wkt, Pattern pattern) {
    Matcher matcher = pattern.matcher(wkt);
    while (matcher.find()) {
      int depth = bracketDepthBefore(wkt, matcher.start());
      if (depth == 1) {
        int code = Integer.parseInt(matcher.group(1));
        if (isValidEpsgRange(code)) {
          return code;
        }
      }
    }
    return null;
  }

  private static int bracketDepthBefore(String text, int index) {
    int depth = 0;
    boolean inQuotes = false;
    for (int i = 0; i < index; i++) {
      char c = text.charAt(i);
      if (c == '"') {
        inQuotes = !inQuotes;
      } else if (!inQuotes) {
        if (c == '[') {
          depth++;
        } else if (c == ']') {
          depth--;
        }
      }
    }
    return depth;
  }

  private static boolean isValidEpsgRange(int code) {
    return code >= 2000 && code <= 100000;
  }

  private static String stripExtension(String fileName) {
    int dot = fileName.lastIndexOf('.');
    return dot > 0 ? fileName.substring(0, dot) : fileName;
  }

  private static String extensionOf(String fileName) {
    int dot = fileName.lastIndexOf('.');
    if (dot < 0 || dot >= fileName.length() - 1) {
      return "";
    }
    return fileName.substring(dot + 1).toLowerCase(Locale.ROOT);
  }

  private static String firstNonBlank(String... values) {
    for (String v : values) {
      if (v != null && !v.isBlank()) {
        return v.trim();
      }
    }
    return null;
  }

  private record TiffInfo(boolean hasCrs, Integer srid, String crsName, boolean hasGeoTransform) {
    static final TiffInfo EMPTY = new TiffInfo(false, null, null, false);
  }

  private record SidecarInfo(
      boolean hasCrs, Integer srid, String crsName, boolean hasGeoTransform, String source) {
    static final SidecarInfo EMPTY = new SidecarInfo(false, null, null, false, "none");
  }

  record ParsedWkt(boolean hasCrs, Integer srid, String crsName) {
    static final ParsedWkt EMPTY = new ParsedWkt(false, null, null);
  }
}
