package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

/** 更新数据集元数据请求：支持重命名与调整所属文件夹（moveToRoot=true 或 folderId=0 表示移回根目录）。 */
@Schema(description = "更新数据集信息请求")
public record GisDatasetUpdateRequest(
    @Schema(description = "新的数据集名称") @Size(max = 160, message = "名称长度不能超过 160") String name,
    @Schema(description = "目标文件夹 ID，0 表示移回根目录") Long folderId,
    @Schema(description = "是否移回根目录") Boolean moveToRoot) {}
