package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

/** 更新逻辑文件夹请求：支持重命名、调整排序与移动父目录（moveToRoot=true 或 parentId=0 表示移至根目录）。 */
@Schema(description = "更新文件夹请求")
public record GisFolderUpdateRequest(
    @Schema(description = "新的文件夹名称") @Size(max = 120, message = "文件夹名称长度不能超过 120") String name,
    @Schema(description = "新的父文件夹 ID，0 表示移至根目录") Long parentId,
    @Schema(description = "是否移至根目录") Boolean moveToRoot,
    @Schema(description = "同级排序序号，越小越靠前") Integer sortOrder) {}
