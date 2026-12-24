package com.gis.console.service.gis.impl;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;
import org.xml.sax.SAXException;

/**
 * 钻孔模板生成与表格解析工具（零第三方依赖，基于 JDK Zip 与禁 XXE 的 DOM XML）。
 *
 * <p>支持标准双表 ZIP（{@code collar.csv} + {@code strata.csv}）、双 Sheet XLSX（{@code collar} + {@code
 * strata}）以及单表扁平 CSV/XLSX。
 */
final class GeologySpreadsheetSupport {

  private static final int MAX_ZIP_ENTRIES = 50;
  private static final long MAX_UNCOMPRESSED_BYTES = 20L * 1024 * 1024;
  private static final byte[] UTF8_BOM = new byte[] {(byte) 0xEF, (byte) 0xBB, (byte) 0xBF};

  private static final String[] COLLAR_HEADERS = {
    "hole_id",
    "hole_name",
    "hole_type",
    "x",
    "y",
    "elevation",
    "total_depth",
    "vertical_datum",
    "survey_date",
    "remarks"
  };

  private static final String[] STRATA_HEADERS = {
    "hole_id",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "lithology_code",
    "top_depth",
    "bottom_depth",
    "geologic_age",
    "genesis",
    "description"
  };

  private static final String[] FLAT_HEADERS = {
    "hole_id",
    "hole_name",
    "hole_type",
    "x",
    "y",
    "elevation",
    "total_depth",
    "vertical_datum",
    "survey_date",
    "remarks",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "lithology_code",
    "top_depth",
    "bottom_depth",
    "geologic_age",
    "genesis",
    "description"
  };

  private static final List<String[]> SAMPLE_COLLAR_ROWS =
      List.of(
          new String[] {
            "ZK01",
            "1号钻孔",
            "geotechnical",
            "114.3000",
            "30.5800",
            "24.5",
            "35.0",
            "CGCS2000_1985",
            "2026-10-12",
            "场地西北角控制孔"
          },
          new String[] {
            "ZK02",
            "2号钻孔",
            "geotechnical",
            "114.3050",
            "30.5800",
            "25.1",
            "36.0",
            "CGCS2000_1985",
            "2026-10-12",
            "场地东北角控制孔"
          },
          new String[] {
            "ZK03",
            "3号钻孔",
            "geotechnical",
            "114.3050",
            "30.5760",
            "23.8",
            "34.0",
            "CGCS2000_1985",
            "2026-10-13",
            "场地东南角控制孔"
          },
          new String[] {
            "ZK04",
            "4号钻孔",
            "geotechnical",
            "114.3000",
            "30.5760",
            "24.0",
            "35.0",
            "CGCS2000_1985",
            "2026-10-13",
            "场地西南角控制孔"
          });

  private static final List<String[]> SAMPLE_STRATA_ROWS =
      List.of(
          new String[] {"ZK01", "1", "Q4ml", "素填土", "fill", "0.0", "2.5", "Q4", "ml", "松散，褐黄色"},
          new String[] {
            "ZK01", "2", "Q3al", "粉质粘土", "silty_clay", "2.5", "11.0", "Q3", "al", "可塑，灰黄色"
          },
          new String[] {
            "ZK01", "3", "N2", "泥岩", "mudstone", "11.0", "22.5", "N2", "l", "强风化至中风化，紫红色"
          },
          new String[] {
            "ZK01", "4", "K1", "中风化砂岩", "sandstone", "22.5", "35.0", "K1", "f", "较完整，浅灰色"
          },
          new String[] {"ZK02", "1", "Q4ml", "素填土", "fill", "0.0", "3.0", "Q4", "ml", "松散，褐黄色"},
          new String[] {
            "ZK02", "2", "Q3al", "粉质粘土", "silty_clay", "3.0", "12.0", "Q3", "al", "可塑，灰黄色"
          },
          new String[] {"ZK02", "3", "N2", "泥岩", "mudstone", "12.0", "24.0", "N2", "l", "中风化，紫红色"},
          new String[] {
            "ZK02", "4", "K1", "中风化砂岩", "sandstone", "24.0", "36.0", "K1", "f", "较完整，浅灰色"
          },
          new String[] {"ZK03", "1", "Q4ml", "素填土", "fill", "0.0", "2.0", "Q4", "ml", "松散，褐黄色"},
          new String[] {
            "ZK03", "2", "Q3al", "粉质粘土", "silty_clay", "2.0", "10.5", "Q3", "al", "硬塑，灰黄色"
          },
          new String[] {"ZK03", "3", "N2", "泥岩", "mudstone", "10.5", "21.5", "N2", "l", "中风化，紫红色"},
          new String[] {
            "ZK03", "4", "K1", "中风化砂岩", "sandstone", "21.5", "34.0", "K1", "f", "较完整，浅灰色"
          },
          new String[] {"ZK04", "1", "Q4ml", "素填土", "fill", "0.0", "2.8", "Q4", "ml", "松散，褐黄色"},
          new String[] {
            "ZK04", "2", "Q3al", "粉质粘土", "silty_clay", "2.8", "11.5", "Q3", "al", "可塑，灰黄色"
          },
          new String[] {"ZK04", "3", "N2", "泥岩", "mudstone", "11.5", "23.0", "N2", "l", "中风化，紫红色"},
          new String[] {
            "ZK04", "4", "K1", "中风化砂岩", "sandstone", "23.0", "35.0", "K1", "f", "较完整，浅灰色"
          });

  private GeologySpreadsheetSupport() {}

  /** 已解析表格数据（含原始行号，1-based 对应文件行，首行为表头）。 */
  record ParsedRow(int rowNumber, Map<String, String> values) {
    String get(String column) {
      String value = values.get(column);
      return value == null ? "" : value.trim();
    }
  }

  /** 解析后的表格模型（双表或单表）。 */
  record ParsedTable(List<String> headers, List<ParsedRow> rows) {}

  /** 钻孔输入包解析结果。 */
  record ParsedBoreholePackage(
      String sourceFormat, boolean dualTable, ParsedTable collar, ParsedTable strata) {}

  static byte[] buildCsvTemplate() {
    Map<String, String[]> collarByHole = new HashMap<>();
    for (String[] row : SAMPLE_COLLAR_ROWS) {
      collarByHole.put(row[0], row);
    }
    List<String[]> flatRows = new ArrayList<>(SAMPLE_STRATA_ROWS.size());
    for (String[] stratum : SAMPLE_STRATA_ROWS) {
      String[] collar = collarByHole.get(stratum[0]);
      String[] combined = new String[FLAT_HEADERS.length];
      System.arraycopy(collar, 0, combined, 0, COLLAR_HEADERS.length);
      System.arraycopy(stratum, 1, combined, COLLAR_HEADERS.length, STRATA_HEADERS.length - 1);
      flatRows.add(combined);
    }
    return encodeCsv(FLAT_HEADERS, flatRows);
  }

  static byte[] buildZipTemplate() {
    try (ByteArrayOutputStream baos = new ByteArrayOutputStream();
        ZipOutputStream zos = new ZipOutputStream(baos, StandardCharsets.UTF_8)) {
      putZipEntry(zos, "collar.csv", encodeCsv(COLLAR_HEADERS, SAMPLE_COLLAR_ROWS));
      putZipEntry(zos, "strata.csv", encodeCsv(STRATA_HEADERS, SAMPLE_STRATA_ROWS));
      zos.finish();
      return baos.toByteArray();
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "生成钻孔 ZIP 模板失败");
    }
  }

  static byte[] buildXlsxTemplate() {
    try (ByteArrayOutputStream baos = new ByteArrayOutputStream();
        ZipOutputStream zos = new ZipOutputStream(baos, StandardCharsets.UTF_8)) {
      putZipEntry(
          zos,
          "[Content_Types].xml",
          """
          <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
          <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Default Extension="xml" ContentType="application/xml"/>
            <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
            <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
            <Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
          </Types>
          """
              .getBytes(StandardCharsets.UTF_8));
      putZipEntry(
          zos,
          "_rels/.rels",
          """
          <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
          <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
          </Relationships>
          """
              .getBytes(StandardCharsets.UTF_8));
      putZipEntry(
          zos,
          "xl/workbook.xml",
          """
          <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
          <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                    xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
            <sheets>
              <sheet name="collar" sheetId="1" r:id="rId1"/>
              <sheet name="strata" sheetId="2" r:id="rId2"/>
            </sheets>
          </workbook>
          """
              .getBytes(StandardCharsets.UTF_8));
      putZipEntry(
          zos,
          "xl/_rels/workbook.xml.rels",
          """
          <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
          <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
            <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
          </Relationships>
          """
              .getBytes(StandardCharsets.UTF_8));
      putZipEntry(
          zos, "xl/worksheets/sheet1.xml", buildSheetXml(COLLAR_HEADERS, SAMPLE_COLLAR_ROWS));
      putZipEntry(
          zos, "xl/worksheets/sheet2.xml", buildSheetXml(STRATA_HEADERS, SAMPLE_STRATA_ROWS));
      zos.finish();
      return baos.toByteArray();
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "生成钻孔 XLSX 模板失败");
    }
  }

  static ParsedBoreholePackage parsePackage(String filename, byte[] bytes) {
    if (bytes == null || bytes.length == 0) {
      throw new BizException(ErrorCode.VALIDATION, "钻孔文件内容为空");
    }
    String lower = filename == null ? "" : filename.trim().toLowerCase(Locale.ROOT);
    if (lower.endsWith(".zip")) {
      return parseZip(bytes);
    }
    if (lower.endsWith(".xlsx")) {
      return parseXlsx(bytes);
    }
    if (lower.endsWith(".csv")) {
      ParsedTable table = parseCsv(bytes);
      return new ParsedBoreholePackage("csv", false, table, table);
    }
    throw new BizException(ErrorCode.VALIDATION, "钻孔文件仅支持 .zip、.xlsx 或 .csv 格式");
  }

  static ParsedTable parseCsv(byte[] bytes) {
    String text = stripBom(new String(bytes, StandardCharsets.UTF_8));
    List<List<String>> rows = readCsvRecords(text);
    return toParsedTable(rows);
  }

  static ParsedBoreholePackage parseZip(byte[] bytes) {
    Map<String, byte[]> entries = unzipSafe(bytes);
    byte[] collarBytes = findCsvEntry(entries, "collar.csv");
    byte[] strataBytes = findCsvEntry(entries, "strata.csv");
    if (collarBytes == null || strataBytes == null) {
      throw new BizException(ErrorCode.VALIDATION, "ZIP 钻孔包必须同时包含 collar.csv 与 strata.csv");
    }
    return new ParsedBoreholePackage("zip", true, parseCsv(collarBytes), parseCsv(strataBytes));
  }

  static ParsedBoreholePackage parseXlsx(byte[] bytes) {
    Map<String, byte[]> entries = unzipSafe(bytes);
    byte[] workbookBytes = findEntryIgnoreCase(entries, "xl/workbook.xml");
    byte[] relsBytes = findEntryIgnoreCase(entries, "xl/_rels/workbook.xml.rels");
    if (workbookBytes == null || relsBytes == null) {
      throw new BizException(ErrorCode.VALIDATION, "无效的 XLSX 文件：缺少工作簿结构");
    }

    List<String> sharedStrings =
        parseSharedStrings(findEntryIgnoreCase(entries, "xl/sharedStrings.xml"));
    Map<String, String> relTargets = parseWorkbookRels(relsBytes);
    Map<String, String> sheetNameToPath = parseWorkbookSheets(workbookBytes, relTargets);
    if (sheetNameToPath.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "XLSX 文件中未找到任何工作表");
    }

    String collarPath = findSheetPathIgnoreCase(sheetNameToPath, "collar");
    String strataPath = findSheetPathIgnoreCase(sheetNameToPath, "strata");
    if (collarPath != null && strataPath != null) {
      byte[] collarXml = findEntryIgnoreCase(entries, collarPath);
      byte[] strataXml = findEntryIgnoreCase(entries, strataPath);
      if (collarXml == null || strataXml == null) {
        throw new BizException(ErrorCode.VALIDATION, "XLSX 文件缺少 collar 或 strata 工作表内容");
      }
      return new ParsedBoreholePackage(
          "xlsx",
          true,
          parseSheetXml(collarXml, sharedStrings),
          parseSheetXml(strataXml, sharedStrings));
    }

    String firstPath = sheetNameToPath.values().iterator().next();
    byte[] firstXml = findEntryIgnoreCase(entries, firstPath);
    if (firstXml == null) {
      throw new BizException(ErrorCode.VALIDATION, "XLSX 工作表内容读取失败");
    }
    ParsedTable single = parseSheetXml(firstXml, sharedStrings);
    return new ParsedBoreholePackage("xlsx", false, single, single);
  }

  private static Map<String, byte[]> unzipSafe(byte[] bytes) {
    Map<String, byte[]> result = new LinkedHashMap<>();
    int count = 0;
    long totalBytes = 0L;
    byte[] buffer = new byte[8192];
    try (ZipInputStream zis =
        new ZipInputStream(new ByteArrayInputStream(bytes), StandardCharsets.UTF_8)) {
      ZipEntry entry;
      while ((entry = zis.getNextEntry()) != null) {
        count++;
        if (count > MAX_ZIP_ENTRIES) {
          throw new BizException(ErrorCode.VALIDATION, "压缩包条目数量超过安全上限 (" + MAX_ZIP_ENTRIES + ")");
        }
        String name = normalizeZipEntryName(entry.getName());
        if (entry.isDirectory()) {
          continue;
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        int read;
        while ((read = zis.read(buffer)) != -1) {
          totalBytes += read;
          if (totalBytes > MAX_UNCOMPRESSED_BYTES) {
            throw new BizException(ErrorCode.VALIDATION, "压缩包解压体积超过安全上限 (20MB)");
          }
          out.write(buffer, 0, read);
        }
        result.put(name, out.toByteArray());
      }
    } catch (BizException ex) {
      throw ex;
    } catch (IOException ex) {
      throw new BizException(ErrorCode.VALIDATION, "压缩包读取失败，请确认文件格式完整");
    }
    return result;
  }

  private static String normalizeZipEntryName(String rawName) {
    if (rawName == null || rawName.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "压缩包存在非法空文件名");
    }
    String normalized = rawName.replace('\\', '/').trim();
    if (normalized.startsWith("/")
        || normalized.contains("..")
        || normalized.contains(":")
        || normalized.contains("\0")) {
      throw new BizException(ErrorCode.VALIDATION, "压缩包包含非法路径（防 Zip Slip）");
    }
    while (normalized.startsWith("./")) {
      normalized = normalized.substring(2);
    }
    return normalized;
  }

  private static byte[] findCsvEntry(Map<String, byte[]> entries, String targetFilename) {
    String lowerTarget = targetFilename.toLowerCase(Locale.ROOT);
    for (Map.Entry<String, byte[]> entry : entries.entrySet()) {
      String path = entry.getKey();
      String lowerPath = path.toLowerCase(Locale.ROOT);
      if (lowerPath.equals(lowerTarget)) {
        return entry.getValue();
      }
      int slash = lowerPath.indexOf('/');
      if (slash > 0 && lowerPath.indexOf('/', slash + 1) < 0) {
        if (lowerPath.substring(slash + 1).equals(lowerTarget)) {
          return entry.getValue();
        }
      }
    }
    return null;
  }

  private static byte[] findEntryIgnoreCase(Map<String, byte[]> entries, String target) {
    String normalized = target.startsWith("/") ? target.substring(1) : target;
    for (Map.Entry<String, byte[]> entry : entries.entrySet()) {
      if (entry.getKey().equalsIgnoreCase(normalized)) {
        return entry.getValue();
      }
    }
    return null;
  }

  private static String findSheetPathIgnoreCase(Map<String, String> sheets, String targetName) {
    for (Map.Entry<String, String> entry : sheets.entrySet()) {
      if (entry.getKey().equalsIgnoreCase(targetName)) {
        return entry.getValue();
      }
    }
    return null;
  }

  private static List<String> parseSharedStrings(byte[] xmlBytes) {
    if (xmlBytes == null) {
      return List.of();
    }
    Document doc = parseXmlSecure(xmlBytes);
    NodeList siNodes = doc.getElementsByTagName("si");
    List<String> strings = new ArrayList<>(siNodes.getLength());
    for (int i = 0; i < siNodes.getLength(); i++) {
      Element si = (Element) siNodes.item(i);
      NodeList tNodes = si.getElementsByTagName("t");
      StringBuilder sb = new StringBuilder();
      for (int j = 0; j < tNodes.getLength(); j++) {
        sb.append(tNodes.item(j).getTextContent());
      }
      strings.add(sb.toString());
    }
    return strings;
  }

  private static Map<String, String> parseWorkbookRels(byte[] relsBytes) {
    Document doc = parseXmlSecure(relsBytes);
    NodeList relNodes = doc.getElementsByTagName("Relationship");
    Map<String, String> rels = new HashMap<>();
    for (int i = 0; i < relNodes.getLength(); i++) {
      Element el = (Element) relNodes.item(i);
      String id = el.getAttribute("Id");
      String target = el.getAttribute("Target").replace('\\', '/');
      if (target.startsWith("/")) {
        target = target.substring(1);
      } else if (!target.startsWith("xl/")) {
        target = "xl/" + target;
      }
      rels.put(id, target);
    }
    return rels;
  }

  private static Map<String, String> parseWorkbookSheets(
      byte[] workbookBytes, Map<String, String> relTargets) {
    Document doc = parseXmlSecure(workbookBytes);
    NodeList sheetNodes = doc.getElementsByTagName("sheet");
    Map<String, String> sheets = new LinkedHashMap<>();
    for (int i = 0; i < sheetNodes.getLength(); i++) {
      Element el = (Element) sheetNodes.item(i);
      String name = el.getAttribute("name").trim();
      String rid =
          el.getAttributeNS(
              "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "id");
      if (rid == null || rid.isBlank()) {
        rid = el.getAttribute("r:id");
      }
      String path = relTargets.get(rid);
      if (path != null) {
        sheets.put(name, path);
      }
    }
    return sheets;
  }

  private static ParsedTable parseSheetXml(byte[] sheetXml, List<String> sharedStrings) {
    Document doc = parseXmlSecure(sheetXml);
    NodeList rowNodes = doc.getElementsByTagName("row");
    List<List<String>> rows = new ArrayList<>();
    for (int i = 0; i < rowNodes.getLength(); i++) {
      Element rowEl = (Element) rowNodes.item(i);
      NodeList cellNodes = rowEl.getElementsByTagName("c");
      Map<Integer, String> byCol = new LinkedHashMap<>();
      int maxCol = -1;
      for (int j = 0; j < cellNodes.getLength(); j++) {
        Element cellEl = (Element) cellNodes.item(j);
        String ref = cellEl.getAttribute("r");
        int colIdx = ref.isBlank() ? maxCol + 1 : columnIndexFromRef(ref);
        String type = cellEl.getAttribute("t");
        String value = readCellValue(cellEl, type, sharedStrings);
        byCol.put(colIdx, value);
        if (colIdx > maxCol) {
          maxCol = colIdx;
        }
      }
      if (maxCol < 0) {
        continue;
      }
      List<String> rowValues = new ArrayList<>(maxCol + 1);
      for (int c = 0; c <= maxCol; c++) {
        rowValues.add(byCol.getOrDefault(c, ""));
      }
      if (isNonEmptyRow(rowValues)) {
        rows.add(rowValues);
      }
    }
    return toParsedTable(rows);
  }

  private static String readCellValue(Element cellEl, String type, List<String> sharedStrings) {
    if ("inlineStr".equals(type)) {
      NodeList isNodes = cellEl.getElementsByTagName("is");
      if (isNodes.getLength() == 0) {
        return "";
      }
      NodeList tNodes = ((Element) isNodes.item(0)).getElementsByTagName("t");
      StringBuilder sb = new StringBuilder();
      for (int i = 0; i < tNodes.getLength(); i++) {
        sb.append(tNodes.item(i).getTextContent());
      }
      return sb.toString();
    }
    NodeList vNodes = cellEl.getElementsByTagName("v");
    if (vNodes.getLength() == 0) {
      return "";
    }
    String raw = vNodes.item(0).getTextContent();
    if ("s".equals(type)) {
      try {
        int idx = Integer.parseInt(raw.trim());
        return idx >= 0 && idx < sharedStrings.size() ? sharedStrings.get(idx) : "";
      } catch (NumberFormatException ex) {
        return raw;
      }
    }
    return raw;
  }

  private static int columnIndexFromRef(String ref) {
    int col = 0;
    for (int i = 0; i < ref.length(); i++) {
      char ch = ref.charAt(i);
      if (ch >= 'A' && ch <= 'Z') {
        col = col * 26 + (ch - 'A' + 1);
      } else if (ch >= 'a' && ch <= 'z') {
        col = col * 26 + (ch - 'a' + 1);
      } else {
        break;
      }
    }
    return Math.max(0, col - 1);
  }

  private static Document parseXmlSecure(byte[] xmlBytes) {
    try {
      DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
      factory.setNamespaceAware(true);
      factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
      factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
      factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
      factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
      factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
      factory.setXIncludeAware(false);
      factory.setExpandEntityReferences(false);
      DocumentBuilder builder = factory.newDocumentBuilder();
      try (InputStream in = new ByteArrayInputStream(xmlBytes)) {
        return builder.parse(in);
      }
    } catch (ParserConfigurationException | SAXException | IOException ex) {
      throw new BizException(ErrorCode.VALIDATION, "XLSX XML 解析失败，请检查文件格式");
    }
  }

  private static ParsedTable toParsedTable(List<List<String>> rows) {
    if (rows.isEmpty()) {
      return new ParsedTable(List.of(), List.of());
    }
    List<String> rawHeaders = rows.getFirst();
    List<String> headers = new ArrayList<>(rawHeaders.size());
    for (String header : rawHeaders) {
      headers.add(stripBom(header).trim().toLowerCase(Locale.ROOT));
    }
    List<ParsedRow> dataRows = new ArrayList<>(Math.max(0, rows.size() - 1));
    for (int i = 1; i < rows.size(); i++) {
      List<String> cells = rows.get(i);
      if (!isNonEmptyRow(cells)) {
        continue;
      }
      Map<String, String> rowMap = new LinkedHashMap<>();
      for (int c = 0; c < headers.size(); c++) {
        String key = headers.get(c);
        if (!key.isEmpty()) {
          String val = c < cells.size() ? cells.get(c) : "";
          rowMap.put(key, val);
        }
      }
      dataRows.add(new ParsedRow(i + 1, rowMap));
    }
    return new ParsedTable(headers, dataRows);
  }

  private static List<List<String>> readCsvRecords(String text) {
    List<List<String>> records = new ArrayList<>();
    List<String> currentRow = new ArrayList<>();
    StringBuilder cell = new StringBuilder();
    boolean inQuotes = false;

    for (int i = 0; i < text.length(); i++) {
      char ch = text.charAt(i);
      if (inQuotes) {
        if (ch == '"') {
          if (i + 1 < text.length() && text.charAt(i + 1) == '"') {
            cell.append('"');
            i++;
          } else {
            inQuotes = false;
          }
        } else {
          cell.append(ch);
        }
      } else {
        if (ch == '"') {
          inQuotes = true;
        } else if (ch == ',') {
          currentRow.add(cell.toString());
          cell.setLength(0);
        } else if (ch == '\r') {
          if (i + 1 < text.length() && text.charAt(i + 1) == '\n') {
            i++;
          }
          currentRow.add(cell.toString());
          cell.setLength(0);
          if (isNonEmptyRow(currentRow)) {
            records.add(currentRow);
          }
          currentRow = new ArrayList<>();
        } else if (ch == '\n') {
          currentRow.add(cell.toString());
          cell.setLength(0);
          if (isNonEmptyRow(currentRow)) {
            records.add(currentRow);
          }
          currentRow = new ArrayList<>();
        } else {
          cell.append(ch);
        }
      }
    }
    if (cell.length() > 0 || !currentRow.isEmpty()) {
      currentRow.add(cell.toString());
      if (isNonEmptyRow(currentRow)) {
        records.add(currentRow);
      }
    }
    return records;
  }

  private static boolean isNonEmptyRow(List<String> cells) {
    for (String cell : cells) {
      if (cell != null && !cell.trim().isEmpty()) {
        return true;
      }
    }
    return false;
  }

  private static byte[] encodeCsv(String[] headers, List<String[]> rows) {
    StringBuilder sb = new StringBuilder();
    appendCsvRow(sb, headers);
    for (String[] row : rows) {
      appendCsvRow(sb, row);
    }
    byte[] body = sb.toString().getBytes(StandardCharsets.UTF_8);
    byte[] withBom = new byte[UTF8_BOM.length + body.length];
    System.arraycopy(UTF8_BOM, 0, withBom, 0, UTF8_BOM.length);
    System.arraycopy(body, 0, withBom, UTF8_BOM.length, body.length);
    return withBom;
  }

  private static void appendCsvRow(StringBuilder sb, String[] cells) {
    for (int i = 0; i < cells.length; i++) {
      if (i > 0) {
        sb.append(',');
      }
      sb.append(escapeCsvCell(cells[i]));
    }
    sb.append("\r\n");
  }

  private static String escapeCsvCell(String value) {
    if (value == null) {
      return "";
    }
    if (value.contains(",")
        || value.contains("\"")
        || value.contains("\n")
        || value.contains("\r")) {
      return "\"" + value.replace("\"", "\"\"") + "\"";
    }
    return value;
  }

  private static byte[] buildSheetXml(String[] headers, List<String[]> rows) {
    StringBuilder sb = new StringBuilder();
    sb.append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
    sb.append(
        "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>");
    appendSheetRow(sb, 1, headers, true);
    for (int i = 0; i < rows.size(); i++) {
      appendSheetRow(sb, i + 2, rows.get(i), false);
    }
    sb.append("</sheetData></worksheet>");
    return sb.toString().getBytes(StandardCharsets.UTF_8);
  }

  private static void appendSheetRow(
      StringBuilder sb, int rowNum, String[] cells, boolean forceText) {
    sb.append("<row r=\"").append(rowNum).append("\">");
    for (int c = 0; c < cells.length; c++) {
      String ref = columnRef(c) + rowNum;
      String val = cells[c] == null ? "" : cells[c];
      if (!forceText && isNumericLiteral(val)) {
        sb.append("<c r=\"").append(ref).append("\"><v>").append(val).append("</v></c>");
      } else {
        sb.append("<c r=\"")
            .append(ref)
            .append("\" t=\"inlineStr\"><is><t>")
            .append(escapeXml(val))
            .append("</t></is></c>");
      }
    }
    sb.append("</row>");
  }

  private static boolean isNumericLiteral(String value) {
    return value.matches("^-?\\d+(\\.\\d+)?$");
  }

  private static String columnRef(int colIndex) {
    StringBuilder sb = new StringBuilder();
    int n = colIndex + 1;
    while (n > 0) {
      int rem = (n - 1) % 26;
      sb.append((char) ('A' + rem));
      n = (n - 1) / 26;
    }
    return sb.reverse().toString();
  }

  private static String escapeXml(String value) {
    return value
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\"", "&quot;")
        .replace("'", "&apos;");
  }

  private static String stripBom(String value) {
    if (value != null && !value.isEmpty() && value.charAt(0) == '\uFEFF') {
      return value.substring(1);
    }
    return value == null ? "" : value;
  }

  private static void putZipEntry(ZipOutputStream zos, String name, byte[] content)
      throws IOException {
    ZipEntry entry = new ZipEntry(name);
    zos.putNextEntry(entry);
    zos.write(content);
    zos.closeEntry();
  }
}
