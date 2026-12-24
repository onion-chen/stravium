package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 发布或更新 GIS 图层请求。 */
public record GisLayerSaveRequest(
    @NotNull(message = "datasetId 不能为空") Long datasetId,
    @NotBlank(message = "slug 不能为空")
        @Pattern(regexp = "^[a-z0-9][a-z0-9_-]{1,119}$", message = "slug 仅支持小写字母、数字、短横线与下划线")
        String slug,
    @NotBlank(message = "名称不能为空") @Size(max = 160, message = "名称长度不能超过 160") String name,
    @NotBlank(message = "serviceType 不能为空")
        @Pattern(
            regexp = "^(wms_wmts|wfs|mvt|terrain|3dtiles|three_model|gravity_field|geology_model)$",
            message =
                "serviceType 仅支持 wms_wmts、wfs、mvt、terrain、3dtiles、three_model、gravity_field 或"
                    + " geology_model")
        String serviceType,
    @Pattern(
            regexp = "^[0-9]+(\\.[0-9]+){1,2}$",
            message = "serviceVersion 格式不合法（示例：1.3.0、1.1.1、2.0.0、1.1.0、1.0.0、1.0）")
        String serviceVersion,
    @Pattern(regexp = "^(public|private)$", message = "visibility 仅支持 public 或 private")
        String visibility,
    @Min(0) @Max(22) Integer minZoom,
    @Min(0) @Max(22) Integer maxZoom,
    Boolean enabled,
    GisStyleConfig style,
    GisGeologyStyleConfig geologyStyle,
    Long folderId) {

  /** 兼容历史 11 参构造（未传 folderId 时保持原目录或归入根目录）。 */
  public GisLayerSaveRequest(
      Long datasetId,
      String slug,
      String name,
      String serviceType,
      String serviceVersion,
      String visibility,
      Integer minZoom,
      Integer maxZoom,
      Boolean enabled,
      GisStyleConfig style,
      GisGeologyStyleConfig geologyStyle) {
    this(
        datasetId,
        slug,
        name,
        serviceType,
        serviceVersion,
        visibility,
        minZoom,
        maxZoom,
        enabled,
        style,
        geologyStyle,
        null);
  }

  /** 兼容历史 10 参构造（非地质模型图层无需传入 geologyStyle）。 */
  public GisLayerSaveRequest(
      Long datasetId,
      String slug,
      String name,
      String serviceType,
      String serviceVersion,
      String visibility,
      Integer minZoom,
      Integer maxZoom,
      Boolean enabled,
      GisStyleConfig style) {
    this(
        datasetId,
        slug,
        name,
        serviceType,
        serviceVersion,
        visibility,
        minZoom,
        maxZoom,
        enabled,
        style,
        null,
        null);
  }
}
