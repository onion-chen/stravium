package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 新建 GIS 数据集请求（支持 vector / imagery / terrain / model_3d / gravity_field / geology）。 */
public record GisDatasetCreateRequest(
    @NotBlank(message = "名称不能为空") @Size(max = 160, message = "名称长度不能超过 160") String name,
    @NotBlank(message = "资产类别不能为空")
        @Pattern(
            regexp = "^(vector|imagery|terrain|model_3d|gravity_field|geology)$",
            message = "category 仅支持 vector、imagery、terrain、model_3d、gravity_field 或 geology")
        String category,
    @NotBlank(message = "rawKey 不能为空") @Size(max = 500, message = "rawKey 长度不能超过 500")
        String rawKey,
    Long folderId) {

  /** 兼容历史 3 参构造（默认归入根目录/未分类）。 */
  public GisDatasetCreateRequest(String name, String category, String rawKey) {
    this(name, category, rawKey, null);
  }
}
