package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.Size;

/** 更新数据集元数据请求：支持重命名与调整所属文件夹（moveToRoot=true 或 folderId=0 表示移回根目录）。 */
public record GisDatasetUpdateRequest(
    @Size(max = 160, message = "名称长度不能超过 160") String name, Long folderId, Boolean moveToRoot) {}
