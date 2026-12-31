package com.gis.console.entity.gis.vo;

import java.util.List;

/** 影像文件原始坐标系探测结果视图。 */
public record ToolboxCrsInspectView(
    String status,
    Integer detectedSrid,
    String detectedCrsName,
    boolean needsManualSrid,
    String message,
    List<FileCrsResult> files) {

  /** 单个影像文件的坐标系探测结果。 */
  public record FileCrsResult(
      String relativePath,
      boolean hasCrs,
      Integer srid,
      String crsName,
      boolean hasGeoTransform,
      String source) {}
}
