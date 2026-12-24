package com.gis.console.service.gis.impl;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.vo.GeologyStratumSummary;
import com.gis.console.entity.gis.vo.GeologyValidateView;
import com.gis.console.entity.gis.vo.GeologyValidationIssue;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.service.gis.CrsCatalog;
import com.gis.console.service.gis.GeologyBoreholeService;
import com.gis.console.service.gis.impl.GeologySpreadsheetSupport.ParsedBoreholePackage;
import com.gis.console.service.gis.impl.GeologySpreadsheetSupport.ParsedRow;
import com.gis.console.service.gis.impl.GeologySpreadsheetSupport.ParsedTable;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

/** 钻孔模板下载与强制数据质检实现：校验显式 SRID、主外键完整性、深度拓扑连续性与非共线几何有效性。 */
@Service
public class GeologyBoreholeServiceImpl implements GeologyBoreholeService {

  private static final double EPS = 1e-9;
  private static final double COLLINEAR_SIN_TOL = 1e-6;
  private static final List<String> REQUIRED_COLLAR_COLS =
      List.of("hole_id", "x", "y", "elevation", "total_depth");
  private static final List<String> REQUIRED_STRATA_COLS =
      List.of("hole_id", "layer_seq", "stratum_code", "stratum_name", "top_depth", "bottom_depth");

  private final GisDatasetMapper datasetMapper;
  private final ObjectStorageClient storageClient;
  private final String rawBucket;

  public GeologyBoreholeServiceImpl(
      GisDatasetMapper datasetMapper,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties) {
    this.datasetMapper = datasetMapper;
    this.storageClient = storageClient;
    this.rawBucket = storageProperties.getS3().getRawBucket();
  }

  @Override
  public TemplateFile generateTemplate(String format) {
    String normalized = format == null ? "" : format.trim().toLowerCase(Locale.ROOT);
    return switch (normalized) {
      case "zip" ->
          new TemplateFile(
              "borehole-template.zip",
              "application/zip",
              GeologySpreadsheetSupport.buildZipTemplate());
      case "xlsx" ->
          new TemplateFile(
              "borehole-template.xlsx",
              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              GeologySpreadsheetSupport.buildXlsxTemplate());
      case "csv" ->
          new TemplateFile(
              "borehole-template.csv",
              "text/csv;charset=UTF-8",
              GeologySpreadsheetSupport.buildCsvTemplate());
      default -> throw new BizException(ErrorCode.VALIDATION, "模板格式仅支持 zip、xlsx 或 csv");
    };
  }

  @Override
  @Transactional(readOnly = true)
  public GeologyValidateView validateUpload(MultipartFile file, Long datasetId, Integer srid) {
    validateSrid(srid);
    if (file != null && !file.isEmpty()) {
      byte[] bytes;
      try {
        bytes = file.getBytes();
      } catch (IOException ex) {
        throw new BizException(ErrorCode.VALIDATION, "上传文件读取失败");
      }
      ParsedBoreholePackage pkg =
          GeologySpreadsheetSupport.parsePackage(file.getOriginalFilename(), bytes);
      return inspectPackage(pkg, srid);
    }
    if (datasetId != null) {
      return validateDataset(datasetId, srid);
    }
    throw new BizException(ErrorCode.VALIDATION, "请上传钻孔文件或提供 datasetId");
  }

  @Override
  @Transactional(readOnly = true)
  public GeologyValidateView validateDataset(Long datasetId, Integer srid) {
    validateSrid(srid);
    if (datasetId == null) {
      throw new BizException(ErrorCode.VALIDATION, "datasetId 不能为空");
    }
    GisDataset dataset = datasetMapper.selectById(datasetId);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    if (!"geology".equals(dataset.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 geology 地质模型数据集支持钻孔质检");
    }
    String safeRawKey = ObjectStorageClient.validateRelativeKey(dataset.getRawKey());
    byte[] bytes;
    try (InputStream in = storageClient.getObject(rawBucket, safeRawKey)) {
      bytes = in.readAllBytes();
    } catch (IOException ex) {
      throw new BizException(ErrorCode.NOT_FOUND, "读取数据集原始钻孔文件失败");
    }
    ParsedBoreholePackage pkg = GeologySpreadsheetSupport.parsePackage(safeRawKey, bytes);
    return inspectPackage(pkg, srid);
  }

  private static void validateSrid(Integer srid) {
    if (srid == null || srid < 2000 || srid > 100000) {
      throw new BizException(ErrorCode.VALIDATION, "必须显式指定合法坐标系 srid（范围 2000–100000）");
    }
  }

  private record CollarRecord(
      int row, String holeId, double x, double y, double elevation, double totalDepth) {}

  private record StratumRecord(
      int row,
      String holeId,
      int layerSeq,
      String stratumCode,
      String stratumName,
      String lithologyCode,
      double topDepth,
      double bottomDepth) {}

  private static final class StratumAgg {
    final String stratumCode;
    final String stratumName;
    final String lithologyCode;
    int occurrenceCount;
    final Set<String> holes = new HashSet<>();
    double totalThickness;
    double minTopDepth = Double.POSITIVE_INFINITY;
    double maxBottomDepth = Double.NEGATIVE_INFINITY;

    StratumAgg(String stratumCode, String stratumName, String lithologyCode) {
      this.stratumCode = stratumCode;
      this.stratumName = stratumName;
      this.lithologyCode = lithologyCode;
    }
  }

  private static GeologyValidateView inspectPackage(ParsedBoreholePackage pkg, int srid) {
    List<GeologyValidationIssue> errors = new ArrayList<>();
    List<GeologyValidationIssue> warnings = new ArrayList<>();

    String collarTableName = pkg.dualTable() ? "collar" : "flat";
    String strataTableName = pkg.dualTable() ? "strata" : "flat";

    checkRequiredHeaders(pkg.collar(), REQUIRED_COLLAR_COLS, collarTableName, errors);
    if (pkg.dualTable()) {
      checkRequiredHeaders(pkg.strata(), REQUIRED_STRATA_COLS, strataTableName, errors);
    } else {
      checkRequiredHeaders(pkg.strata(), REQUIRED_STRATA_COLS, strataTableName, errors);
    }

    Map<String, CollarRecord> collars = new LinkedHashMap<>();
    if (errors.isEmpty()) {
      parseCollars(pkg.collar(), pkg.dualTable(), collarTableName, collars, errors);
    }

    List<StratumRecord> strata = new ArrayList<>();
    if (hasAllHeaders(pkg.strata(), REQUIRED_STRATA_COLS)) {
      parseStrata(pkg.strata(), strataTableName, collars, strata, errors);
    }

    // 深度拓扑校验
    Map<String, List<StratumRecord>> strataByHole = new LinkedHashMap<>();
    for (StratumRecord s : strata) {
      strataByHole.computeIfAbsent(s.holeId(), k -> new ArrayList<>()).add(s);
    }
    for (Map.Entry<String, List<StratumRecord>> entry : strataByHole.entrySet()) {
      String holeId = entry.getKey();
      List<StratumRecord> holeLayers = entry.getValue();
      holeLayers.sort(Comparator.comparingInt(StratumRecord::layerSeq));
      CollarRecord collar = collars.get(holeId);

      for (int i = 0; i < holeLayers.size(); i++) {
        StratumRecord curr = holeLayers.get(i);
        if (curr.topDepth() < -EPS) {
          errors.add(
              new GeologyValidationIssue(
                  "NEGATIVE_TOP_DEPTH",
                  strataTableName,
                  curr.row(),
                  holeId,
                  "top_depth",
                  "层顶埋深不能小于 0"));
        }
        if (curr.bottomDepth() <= curr.topDepth() + EPS) {
          errors.add(
              new GeologyValidationIssue(
                  "INVALID_LAYER_DEPTH",
                  strataTableName,
                  curr.row(),
                  holeId,
                  "bottom_depth",
                  "层底埋深必须严格大于层顶埋深"));
        }
        if (collar != null && curr.bottomDepth() > collar.totalDepth() + EPS) {
          errors.add(
              new GeologyValidationIssue(
                  "EXCEEDS_TOTAL_DEPTH",
                  strataTableName,
                  curr.row(),
                  holeId,
                  "bottom_depth",
                  "层底埋深 (" + curr.bottomDepth() + ") 超过终孔深度 (" + collar.totalDepth() + ")"));
        }
        if (i > 0) {
          StratumRecord prev = holeLayers.get(i - 1);
          if (curr.layerSeq() <= prev.layerSeq()) {
            errors.add(
                new GeologyValidationIssue(
                    "NON_INCREASING_LAYER_SEQ",
                    strataTableName,
                    curr.row(),
                    holeId,
                    "layer_seq",
                    "同一钻孔内 layer_seq 必须严格递增（当前 "
                        + curr.layerSeq()
                        + " <= 前一层 "
                        + prev.layerSeq()
                        + "）"));
          }
          if (prev.bottomDepth() > curr.topDepth() + EPS) {
            errors.add(
                new GeologyValidationIssue(
                    "DEPTH_OVERLAP",
                    strataTableName,
                    curr.row(),
                    holeId,
                    "top_depth",
                    "相邻地层深度重叠：前层底深 " + prev.bottomDepth() + " > 当前层顶深 " + curr.topDepth()));
          } else if (prev.bottomDepth() + EPS < curr.topDepth()) {
            warnings.add(
                new GeologyValidationIssue(
                    "CORE_GAP",
                    strataTableName,
                    curr.row(),
                    holeId,
                    "top_depth",
                    "存在缺芯间隙：" + prev.bottomDepth() + "m 至 " + curr.topDepth() + "m"));
          }
        }
      }
    }

    // 钻孔无分层告警
    for (CollarRecord collar : collars.values()) {
      if (!strataByHole.containsKey(collar.holeId())) {
        warnings.add(
            new GeologyValidationIssue(
                "BOREHOLE_WITHOUT_STRATA",
                collarTableName,
                collar.row(),
                collar.holeId(),
                "hole_id",
                "钻孔无任何地层分层记录"));
      }
    }

    // 几何有效性：至少 3 个非共线钻孔
    List<CollarRecord> collarList = new ArrayList<>(collars.values());
    if (collarList.size() < 3) {
      errors.add(
          new GeologyValidationIssue(
              "INSUFFICIENT_BOREHOLES",
              collarTableName,
              null,
              null,
              "hole_id",
              "有效钻孔数量不足：至少需要 3 个非共线钻孔（当前 " + collarList.size() + " 个）"));
    } else if (!hasNonCollinearTriple(collarList)) {
      errors.add(
          new GeologyValidationIssue(
              "COLLINEAR_BOREHOLES", collarTableName, null, null, "x,y", "所有钻孔近似共线，无法构建二维插值曲面"));
    }

    // 统计范围与地层摘要
    Double minX = null;
    Double maxX = null;
    Double minY = null;
    Double maxY = null;
    Double minElev = null;
    Double maxElev = null;
    Double maxDepth = null;
    for (CollarRecord c : collarList) {
      minX = minX == null ? c.x() : Math.min(minX, c.x());
      maxX = maxX == null ? c.x() : Math.max(maxX, c.x());
      minY = minY == null ? c.y() : Math.min(minY, c.y());
      maxY = maxY == null ? c.y() : Math.max(maxY, c.y());
      minElev = minElev == null ? c.elevation() : Math.min(minElev, c.elevation());
      maxElev = maxElev == null ? c.elevation() : Math.max(maxElev, c.elevation());
      maxDepth = maxDepth == null ? c.totalDepth() : Math.max(maxDepth, c.totalDepth());
    }

    Map<String, StratumAgg> aggMap = new LinkedHashMap<>();
    for (StratumRecord s : strata) {
      StratumAgg agg =
          aggMap.computeIfAbsent(
              s.stratumCode(),
              k -> new StratumAgg(s.stratumCode(), s.stratumName(), s.lithologyCode()));
      agg.occurrenceCount++;
      agg.holes.add(s.holeId());
      double thickness = Math.max(0.0, s.bottomDepth() - s.topDepth());
      agg.totalThickness += thickness;
      agg.minTopDepth = Math.min(agg.minTopDepth, s.topDepth());
      agg.maxBottomDepth = Math.max(agg.maxBottomDepth, s.bottomDepth());
    }
    List<GeologyStratumSummary> summaries = new ArrayList<>(aggMap.size());
    for (StratumAgg agg : aggMap.values()) {
      double avgThickness =
          agg.occurrenceCount > 0 ? round3(agg.totalThickness / agg.occurrenceCount) : 0.0;
      summaries.add(
          new GeologyStratumSummary(
              agg.stratumCode,
              agg.stratumName,
              agg.lithologyCode,
              agg.occurrenceCount,
              agg.holes.size(),
              avgThickness,
              round3(agg.minTopDepth),
              round3(agg.maxBottomDepth)));
    }

    return new GeologyValidateView(
        errors.isEmpty(),
        srid,
        CrsCatalog.resolveDisplayName(srid),
        pkg.sourceFormat(),
        collarList.size(),
        strata.size(),
        summaries.size(),
        minX,
        minY,
        maxX,
        maxY,
        minElev,
        maxElev,
        maxDepth,
        errors,
        warnings,
        summaries);
  }

  private static void checkRequiredHeaders(
      ParsedTable table,
      List<String> required,
      String tableName,
      List<GeologyValidationIssue> errors) {
    Set<String> present = new HashSet<>(table.headers());
    for (String col : required) {
      if (!present.contains(col)) {
        errors.add(
            new GeologyValidationIssue("MISSING_COLUMN", tableName, 1, null, col, "缺少必填列: " + col));
      }
    }
  }

  private static boolean hasAllHeaders(ParsedTable table, List<String> required) {
    Set<String> present = new HashSet<>(table.headers());
    return present.containsAll(required);
  }

  private static void parseCollars(
      ParsedTable table,
      boolean dualTable,
      String tableName,
      Map<String, CollarRecord> collars,
      List<GeologyValidationIssue> errors) {
    for (ParsedRow row : table.rows()) {
      String holeId = row.get("hole_id");
      if (holeId.isEmpty()) {
        errors.add(
            new GeologyValidationIssue(
                "REQUIRED_FIELD", tableName, row.rowNumber(), null, "hole_id", "hole_id 不能为空"));
        continue;
      }
      Double x = parseDouble(row, "x", tableName, holeId, errors);
      Double y = parseDouble(row, "y", tableName, holeId, errors);
      Double elev = parseDouble(row, "elevation", tableName, holeId, errors);
      Double totalDepth = parseDouble(row, "total_depth", tableName, holeId, errors);
      if (x == null || y == null || elev == null || totalDepth == null) {
        continue;
      }
      if (totalDepth <= 0.0) {
        errors.add(
            new GeologyValidationIssue(
                "INVALID_TOTAL_DEPTH",
                tableName,
                row.rowNumber(),
                holeId,
                "total_depth",
                "终孔深度必须大于 0"));
        continue;
      }

      CollarRecord existing = collars.get(holeId);
      if (existing != null) {
        if (dualTable) {
          errors.add(
              new GeologyValidationIssue(
                  "DUPLICATE_HOLE_ID",
                  tableName,
                  row.rowNumber(),
                  holeId,
                  "hole_id",
                  "孔口表 hole_id 重复: " + holeId));
        } else if (Math.abs(existing.x() - x) > EPS
            || Math.abs(existing.y() - y) > EPS
            || Math.abs(existing.elevation() - elev) > EPS
            || Math.abs(existing.totalDepth() - totalDepth) > EPS) {
          errors.add(
              new GeologyValidationIssue(
                  "INCONSISTENT_COLLAR",
                  tableName,
                  row.rowNumber(),
                  holeId,
                  "hole_id",
                  "单表中同一钻孔 " + holeId + " 的孔口坐标/标高/终孔深度不一致"));
        }
        continue;
      }
      collars.put(holeId, new CollarRecord(row.rowNumber(), holeId, x, y, elev, totalDepth));
    }
  }

  private static void parseStrata(
      ParsedTable table,
      String tableName,
      Map<String, CollarRecord> collars,
      List<StratumRecord> strata,
      List<GeologyValidationIssue> errors) {
    for (ParsedRow row : table.rows()) {
      String holeId = row.get("hole_id");
      if (holeId.isEmpty()) {
        errors.add(
            new GeologyValidationIssue(
                "REQUIRED_FIELD", tableName, row.rowNumber(), null, "hole_id", "hole_id 不能为空"));
        continue;
      }
      if (!collars.containsKey(holeId)) {
        errors.add(
            new GeologyValidationIssue(
                "UNKNOWN_HOLE_ID",
                tableName,
                row.rowNumber(),
                holeId,
                "hole_id",
                "外键缺失：钻孔 " + holeId + " 不存在于孔口表"));
      }
      Integer layerSeq = parseInt(row, "layer_seq", tableName, holeId, errors);
      String stratumCode = row.get("stratum_code");
      if (stratumCode.isEmpty()) {
        errors.add(
            new GeologyValidationIssue(
                "REQUIRED_FIELD",
                tableName,
                row.rowNumber(),
                holeId,
                "stratum_code",
                "stratum_code 不能为空"));
      }
      String stratumName = row.get("stratum_name");
      if (stratumName.isEmpty()) {
        errors.add(
            new GeologyValidationIssue(
                "REQUIRED_FIELD",
                tableName,
                row.rowNumber(),
                holeId,
                "stratum_name",
                "stratum_name 不能为空"));
      }
      String lithologyCode = row.get("lithology_code");
      Double topDepth = parseDouble(row, "top_depth", tableName, holeId, errors);
      Double bottomDepth = parseDouble(row, "bottom_depth", tableName, holeId, errors);
      if (layerSeq == null
          || stratumCode.isEmpty()
          || stratumName.isEmpty()
          || topDepth == null
          || bottomDepth == null) {
        continue;
      }
      if (layerSeq < 1) {
        errors.add(
            new GeologyValidationIssue(
                "INVALID_LAYER_SEQ",
                tableName,
                row.rowNumber(),
                holeId,
                "layer_seq",
                "layer_seq 必须为正整数（从 1 开始）"));
        continue;
      }
      strata.add(
          new StratumRecord(
              row.rowNumber(),
              holeId,
              layerSeq,
              stratumCode,
              stratumName,
              lithologyCode.isEmpty() ? null : lithologyCode,
              topDepth,
              bottomDepth));
    }
  }

  private static Double parseDouble(
      ParsedRow row,
      String field,
      String tableName,
      String holeId,
      List<GeologyValidationIssue> errors) {
    String raw = row.get(field);
    if (raw.isEmpty()) {
      errors.add(
          new GeologyValidationIssue(
              "REQUIRED_FIELD", tableName, row.rowNumber(), holeId, field, field + " 不能为空"));
      return null;
    }
    try {
      double value = Double.parseDouble(raw);
      if (!Double.isFinite(value)) {
        errors.add(
            new GeologyValidationIssue(
                "INVALID_NUMBER", tableName, row.rowNumber(), holeId, field, field + " 必须为有限数值"));
        return null;
      }
      return value;
    } catch (NumberFormatException ex) {
      errors.add(
          new GeologyValidationIssue(
              "INVALID_NUMBER",
              tableName,
              row.rowNumber(),
              holeId,
              field,
              field + " 不是合法数值: " + raw));
      return null;
    }
  }

  private static Integer parseInt(
      ParsedRow row,
      String field,
      String tableName,
      String holeId,
      List<GeologyValidationIssue> errors) {
    String raw = row.get(field);
    if (raw.isEmpty()) {
      errors.add(
          new GeologyValidationIssue(
              "REQUIRED_FIELD", tableName, row.rowNumber(), holeId, field, field + " 不能为空"));
      return null;
    }
    try {
      if (raw.contains(".")) {
        double d = Double.parseDouble(raw);
        if (Math.rint(d) != d) {
          throw new NumberFormatException("not integer");
        }
        return (int) d;
      }
      return Integer.parseInt(raw);
    } catch (NumberFormatException ex) {
      errors.add(
          new GeologyValidationIssue(
              "INVALID_INTEGER",
              tableName,
              row.rowNumber(),
              holeId,
              field,
              field + " 必须为整数: " + raw));
      return null;
    }
  }

  private static boolean hasNonCollinearTriple(List<CollarRecord> points) {
    CollarRecord p0 = points.getFirst();
    for (int i = 1; i < points.size(); i++) {
      CollarRecord p1 = points.get(i);
      double dx1 = p1.x() - p0.x();
      double dy1 = p1.y() - p0.y();
      double len1 = Math.hypot(dx1, dy1);
      if (len1 <= EPS) {
        continue;
      }
      for (int j = i + 1; j < points.size(); j++) {
        CollarRecord p2 = points.get(j);
        double dx2 = p2.x() - p0.x();
        double dy2 = p2.y() - p0.y();
        double len2 = Math.hypot(dx2, dy2);
        if (len2 <= EPS) {
          continue;
        }
        double cross = Math.abs(dx1 * dy2 - dy1 * dx2);
        double sinTheta = cross / (len1 * len2);
        if (sinTheta > COLLINEAR_SIN_TOL && cross > EPS) {
          return true;
        }
      }
    }
    return false;
  }

  private static double round3(double val) {
    return Math.round(val * 1000.0) / 1000.0;
  }
}
