package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.NotEmpty;
import java.util.List;

/** 批量移动数据集或图层至目标文件夹请求（folderId 为 null 或 0 表示移回根目录/未分类）。 */
public record GisBatchMoveFolderRequest(
    @NotEmpty(message = "待移动 ID 列表不能为空") List<Long> ids, Long folderId) {}
