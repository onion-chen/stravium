package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 新建 GIS 数据集请求（支持 vector / imagery / terrain / model_3d / gravity_field / geology）。 */
@Schema(description = "登记新数据集请求")
public record GisDatasetCreateRequest(
    @Schema(description = "数据集显示名称")
        @NotBlank(message = "名称不能为空")
        @Size(max = 160, message = "名称长度不能超过 160")
        String name,
    @Schema(description = "数据类别：vector、imagery、terrain、model_3d、gravity_field 或 geology")
        @NotBlank(message = "资产类别不能为空")
        @Pattern(
            regexp = "^(vector|imagery|terrain|model_3d|gravity_field|geology)$",
            message = "category 仅支持 vector、imagery、terrain、model_3d、gravity_field 或 geology")
        String category,
    @Schema(description = "原始文件在存储中的相对路径")
        @NotBlank(message = "rawKey 不能为空")
        @Size(max = 500, message = "rawKey 长度不能超过 500")
        String rawKey,
    @Schema(description = "归属的逻辑文件夹 ID，不传归入根目录") Long folderId) {

  /** 兼容历史 3 参构造（默认归入根目录/未分类）。 */
  public GisDatasetCreateRequest(String name, String category, String rawKey) {
    this(name, category, rawKey, null);
  }
}
