package com.gis.console.service.gis;

import com.gis.console.entity.gis.vo.CrsOptionView;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

/**
 * 标准坐标系（CRS）目录：按 EPSG / OGC / GB/T 22021（CGCS2000）规范收录常用地理与投影坐标系。
 *
 * <p>供控制台重投影选择器、数据集列表与派生数据集命名统一引用，避免直接暴露抽象 SRID 数字。
 */
public final class CrsCatalog {

  private static final String GROUP_COMMON = "common";
  private static final String GROUP_CGCS2000_GEO = "cgcs2000_geo";
  private static final String GROUP_CGCS2000_3DEG_CM = "cgcs2000_3deg_cm";
  private static final String GROUP_CGCS2000_3DEG_ZONE = "cgcs2000_3deg_zone";
  private static final String GROUP_CGCS2000_6DEG = "cgcs2000_6deg";
  private static final String GROUP_UTM_WGS84_NORTH = "utm_wgs84_north";
  private static final String GROUP_LEGACY_CN = "legacy_cn";

  private static final String LABEL_COMMON = "国际与 Web 常用";
  private static final String LABEL_CGCS2000_GEO = "中国国家标准（CGCS2000 地理坐标）";
  private static final String LABEL_CGCS2000_3DEG_CM = "CGCS2000 高斯-克吕格 3度带（无带号）";
  private static final String LABEL_CGCS2000_3DEG_ZONE = "CGCS2000 高斯-克吕格 3度带（含带号）";
  private static final String LABEL_CGCS2000_6DEG = "CGCS2000 高斯-克吕格 6度带";
  private static final String LABEL_UTM_WGS84_NORTH = "WGS 84 / UTM 北半球（覆盖中国）";
  private static final String LABEL_LEGACY_CN = "历史中国坐标系";

  private static final Map<Integer, String> CGCS2000_3DEG_CM_CITIES =
      Map.of(
          105, "（成都、重庆、贵阳、银川等）",
          108, "（西安、兰州、南宁等）",
          111, "（太原、呼和浩特、海口等）",
          114, "（武汉、郑州、石家庄、广州、深圳、香港、长沙等）",
          117, "（北京、天津、济南、合肥、南昌、福州、厦门等）",
          120, "（上海、南京、杭州、苏州、宁波、青岛等）");

  private static final List<CrsOptionView> OPTIONS;
  private static final Map<Integer, CrsOptionView> BY_SRID;

  static {
    List<CrsOptionView> list = new ArrayList<>();

    // 1. 国际与 Web 常用
    list.add(
        new CrsOptionView(
            4326,
            "EPSG:4326",
            "WGS 84 地理坐标系",
            "WGS 84",
            "geographic",
            GROUP_COMMON,
            LABEL_COMMON,
            "degree",
            null,
            "全球",
            true));
    list.add(
        new CrsOptionView(
            3857,
            "EPSG:3857",
            "WGS 84 / Web 墨卡托投影",
            "WGS 84 / Pseudo-Mercator",
            "projected",
            GROUP_COMMON,
            LABEL_COMMON,
            "metre",
            null,
            "全球 Web 地图切片",
            true));
    list.add(
        new CrsOptionView(
            4269,
            "EPSG:4269",
            "NAD83 北美大地坐标系",
            "NAD83",
            "geographic",
            GROUP_COMMON,
            LABEL_COMMON,
            "degree",
            null,
            "北美洲",
            false));
    list.add(
        new CrsOptionView(
            4258,
            "EPSG:4258",
            "ETRS89 欧洲大地坐标系",
            "ETRS89",
            "geographic",
            GROUP_COMMON,
            LABEL_COMMON,
            "degree",
            null,
            "欧洲",
            false));

    // 2. 中国国家标准 CGCS2000 地理坐标
    list.add(
        new CrsOptionView(
            4490,
            "EPSG:4490",
            "CGCS2000 国家大地坐标系",
            "China Geodetic Coordinate System 2000",
            "geographic",
            GROUP_CGCS2000_GEO,
            LABEL_CGCS2000_GEO,
            "degree",
            null,
            "中国全域",
            true));

    // 3. CGCS2000 高斯-克吕格 3度带（无带号，EPSG:4534-4554，中央子午线 75°E-135°E）
    for (int i = 0; i <= 20; i++) {
      int srid = 4534 + i;
      int cm = 75 + i * 3;
      int zoneNo = 25 + i;
      String cities = CGCS2000_3DEG_CM_CITIES.getOrDefault(cm, "");
      boolean recommended = CGCS2000_3DEG_CM_CITIES.containsKey(cm);
      double minLon = cm - 1.5;
      double maxLon = cm + 1.5;
      list.add(
          new CrsOptionView(
              srid,
              "EPSG:" + srid,
              "CGCS2000 / 高斯-克吕格 3度带（中央子午线 " + cm + "°E，无带号）",
              "CGCS2000 / 3-degree Gauss-Kruger CM " + cm + "E",
              "projected",
              GROUP_CGCS2000_3DEG_CM,
              LABEL_CGCS2000_3DEG_CM,
              "metre",
              "中央子午线 " + cm + "°E（" + zoneNo + "带，无带号）",
              formatLon(minLon) + "°E–" + formatLon(maxLon) + "°E" + cities,
              recommended));
    }

    // 4. CGCS2000 高斯-克吕格 3度带（含带号，EPSG:4513-4533，25-45带）
    for (int i = 0; i <= 20; i++) {
      int srid = 4513 + i;
      int zoneNo = 25 + i;
      int cm = 75 + i * 3;
      double minLon = cm - 1.5;
      double maxLon = cm + 1.5;
      String cities = CGCS2000_3DEG_CM_CITIES.getOrDefault(cm, "");
      list.add(
          new CrsOptionView(
              srid,
              "EPSG:" + srid,
              "CGCS2000 / 高斯-克吕格 3度带 第" + zoneNo + "带（含带号，" + cm + "°E）",
              "CGCS2000 / 3-degree Gauss-Kruger zone " + zoneNo,
              "projected",
              GROUP_CGCS2000_3DEG_ZONE,
              LABEL_CGCS2000_3DEG_ZONE,
              "metre",
              "第" + zoneNo + "带（中央子午线 " + cm + "°E，含带号）",
              formatLon(minLon) + "°E–" + formatLon(maxLon) + "°E" + cities,
              false));
    }

    // 5. CGCS2000 高斯-克吕格 6度带（含带号 EPSG:4491-4501，无带号 EPSG:4502-4512）
    for (int i = 0; i <= 10; i++) {
      int srid = 4491 + i;
      int zoneNo = 13 + i;
      int cm = 75 + i * 6;
      list.add(
          new CrsOptionView(
              srid,
              "EPSG:" + srid,
              "CGCS2000 / 高斯-克吕格 6度带 第" + zoneNo + "带（含带号，" + cm + "°E）",
              "CGCS2000 / Gauss-Kruger zone " + zoneNo,
              "projected",
              GROUP_CGCS2000_6DEG,
              LABEL_CGCS2000_6DEG,
              "metre",
              "第" + zoneNo + "带（中央子午线 " + cm + "°E，含带号）",
              (cm - 3) + "°E–" + (cm + 3) + "°E",
              false));
    }
    for (int i = 0; i <= 10; i++) {
      int srid = 4502 + i;
      int zoneNo = 13 + i;
      int cm = 75 + i * 6;
      list.add(
          new CrsOptionView(
              srid,
              "EPSG:" + srid,
              "CGCS2000 / 高斯-克吕格 6度带（中央子午线 " + cm + "°E，无带号）",
              "CGCS2000 / Gauss-Kruger CM " + cm + "E",
              "projected",
              GROUP_CGCS2000_6DEG,
              LABEL_CGCS2000_6DEG,
              "metre",
              "中央子午线 " + cm + "°E（" + zoneNo + "带，无带号）",
              (cm - 3) + "°E–" + (cm + 3) + "°E",
              false));
    }

    // 6. WGS 84 / UTM 北半球（覆盖中国 43N-53N，EPSG:32643-32653）
    for (int i = 0; i <= 10; i++) {
      int zoneNo = 43 + i;
      int srid = 32600 + zoneNo;
      int minLon = (zoneNo - 31) * 6;
      int maxLon = (zoneNo - 30) * 6;
      boolean recommended = zoneNo >= 49 && zoneNo <= 51;
      list.add(
          new CrsOptionView(
              srid,
              "EPSG:" + srid,
              "WGS 84 / UTM " + zoneNo + "N 投影",
              "WGS 84 / UTM zone " + zoneNo + "N",
              "projected",
              GROUP_UTM_WGS84_NORTH,
              LABEL_UTM_WGS84_NORTH,
              "metre",
              "UTM 北半球 " + zoneNo + "N",
              minLon + "°E–" + maxLon + "°E",
              recommended));
    }

    // 7. 历史中国坐标系
    list.add(
        new CrsOptionView(
            4610,
            "EPSG:4610",
            "1980 西安地理坐标系",
            "Xian 1980",
            "geographic",
            GROUP_LEGACY_CN,
            LABEL_LEGACY_CN,
            "degree",
            null,
            "中国历史存量数据",
            false));
    list.add(
        new CrsOptionView(
            4214,
            "EPSG:4214",
            "1954 北京地理坐标系",
            "Beijing 1954",
            "geographic",
            GROUP_LEGACY_CN,
            LABEL_LEGACY_CN,
            "degree",
            null,
            "中国历史存量数据",
            false));

    OPTIONS = Collections.unmodifiableList(list);
    Map<Integer, CrsOptionView> index = new LinkedHashMap<>();
    for (CrsOptionView option : list) {
      index.put(option.srid(), option);
    }
    BY_SRID = Collections.unmodifiableMap(index);
  }

  private CrsCatalog() {}

  /** 返回全部收录的标准坐标系清单。 */
  public static List<CrsOptionView> listAll() {
    return OPTIONS;
  }

  /** 按关键词、类型（geographic / projected）与分组标识过滤标准坐标系。 */
  public static List<CrsOptionView> search(String q, String type, String group) {
    String keyword = normalizeLower(q);
    String typeFilter = normalizeLower(type);
    String groupFilter = normalizeLower(group);
    if (keyword == null && typeFilter == null && groupFilter == null) {
      return OPTIONS;
    }
    List<CrsOptionView> matched = new ArrayList<>();
    for (CrsOptionView option : OPTIONS) {
      if (typeFilter != null && !option.type().equalsIgnoreCase(typeFilter)) {
        continue;
      }
      if (groupFilter != null && !option.group().equalsIgnoreCase(groupFilter)) {
        continue;
      }
      if (keyword != null && !matchesKeyword(option, keyword)) {
        continue;
      }
      matched.add(option);
    }
    return matched;
  }

  /** 根据 EPSG SRID 精确查找标准坐标系信息。 */
  public static Optional<CrsOptionView> findBySrid(Integer srid) {
    if (srid == null) {
      return Optional.empty();
    }
    return Optional.ofNullable(BY_SRID.get(srid));
  }

  /** 解析用于界面展示的标准坐标系全称，未知 SRID 回退为 {@code EPSG:{srid}}。 */
  public static String resolveDisplayName(Integer srid) {
    if (srid == null) {
      return null;
    }
    CrsOptionView option = BY_SRID.get(srid);
    return option != null ? option.name() + " (" + option.code() + ")" : "EPSG:" + srid;
  }

  /** 解析用于派生数据集默认命名的简洁坐标系标签。 */
  public static String resolveShortLabel(int srid) {
    CrsOptionView option = BY_SRID.get(srid);
    if (option == null) {
      return "EPSG:" + srid;
    }
    return switch (srid) {
      case 4326 -> "WGS 84 EPSG:4326";
      case 3857 -> "Web墨卡托 EPSG:3857";
      case 4490 -> "CGCS2000 EPSG:4490";
      case 4610 -> "西安80 EPSG:4610";
      case 4214 -> "北京54 EPSG:4214";
      case 4269 -> "NAD83 EPSG:4269";
      case 4258 -> "ETRS89 EPSG:4258";
      default -> option.name() + " " + option.code();
    };
  }

  private static boolean matchesKeyword(CrsOptionView option, String keyword) {
    return String.valueOf(option.srid()).contains(keyword)
        || containsIgnoreCase(option.code(), keyword)
        || containsIgnoreCase(option.name(), keyword)
        || containsIgnoreCase(option.englishName(), keyword)
        || containsIgnoreCase(option.groupLabel(), keyword)
        || containsIgnoreCase(option.zone(), keyword)
        || containsIgnoreCase(option.areaOfUse(), keyword);
  }

  private static boolean containsIgnoreCase(String value, String lowerKeyword) {
    return value != null && value.toLowerCase(Locale.ROOT).contains(lowerKeyword);
  }

  private static String normalizeLower(String value) {
    if (value == null || value.isBlank()) {
      return null;
    }
    return value.trim().toLowerCase(Locale.ROOT);
  }

  private static String formatLon(double lon) {
    if (lon == Math.rint(lon)) {
      return String.valueOf((int) lon);
    }
    return String.valueOf(lon);
  }
}
