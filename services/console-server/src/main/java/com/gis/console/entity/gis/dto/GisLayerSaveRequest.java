package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 发布或更新 GIS 图层请求。 */
@Schema(description = "发布或更新图层请求")
public record GisLayerSaveRequest(
    @Schema(description = "关联的数据集 ID") @NotNull(message = "datasetId 不能为空") Long datasetId,
    @Schema(description = "图层唯一短标识，仅支持小写字母、数字、短横线与下划线")
        @NotBlank(message = "slug 不能为空")
        @Pattern(regexp = "^[a-z0-9][a-z0-9_-]{1,119}$", message = "slug 仅支持小写字母、数字、短横线与下划线")
        String slug,
    @Schema(description = "图层显示名称")
        @NotBlank(message = "名称不能为空")
        @Size(max = 160, message = "名称长度不能超过 160")
        String name,
    @Schema(
            description =
                "服务类型：wms_wmts、wfs、mvt、terrain、3dtiles、three_model、gravity_field 或 geology_model")
        @NotBlank(message = "serviceType 不能为空")
        @Pattern(
            regexp = "^(wms_wmts|wfs|mvt|terrain|3dtiles|three_model|gravity_field|geology_model)$",
            message =
                "serviceType 仅支持 wms_wmts、wfs、mvt、terrain、3dtiles、three_model、gravity_field 或"
                    + " geology_model")
        String serviceType,
    @Schema(description = "服务协议版本号，如 1.3.0、2.0.0、1.0.0")
        @Pattern(
            regexp = "^[0-9]+(\\.[0-9]+){1,2}$",
            message = "serviceVersion 格式不合法（示例：1.3.0、1.1.1、2.0.0、1.1.0、1.0.0、1.0）")
        String serviceVersion,
    @Schema(description = "可见性：public 公开或 private 私有")
        @Pattern(regexp = "^(public|private)$", message = "visibility 仅支持 public 或 private")
        String visibility,
    @Schema(description = "最小显示缩放级别（0–22）") @Min(0) @Max(22) Integer minZoom,
    @Schema(description = "最大显示缩放级别（0–22）") @Min(0) @Max(22) Integer maxZoom,
    @Schema(description = "是否启用该图层服务") Boolean enabled,
    @Schema(description = "矢量/影像图层渲染样式配置") GisStyleConfig style,
    @Schema(description = "三维地质模型专属样式配置") GisGeologyStyleConfig geologyStyle,
    @Schema(description = "归属的逻辑文件夹 ID，不传保持原目录或归入根目录") Long folderId,
    @Schema(description = "三维白模（3D Tiles）样式配置（单色或按高度色带）")
        GisWhiteModelStyleConfig whiteModelStyle) {

  /** 兼容历史 12 参构造（未传 whiteModelStyle 时保留现有白模样式）。 */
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
      GisGeologyStyleConfig geologyStyle,
      Long folderId) {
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
        folderId,
        null);
  }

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
