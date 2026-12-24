package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.Size;

/** 更新逻辑文件夹请求：支持重命名、调整排序与移动父目录（moveToRoot=true 或 parentId=0 表示移至根目录）。 */
public record GisFolderUpdateRequest(
    @Size(max = 120, message = "文件夹名称长度不能超过 120") String name,
    Long parentId,
    Boolean moveToRoot,
    Integer sortOrder) {}
