package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotEmpty;
import java.util.List;

/** 批量移动数据集或图层至目标文件夹请求（folderId 为 null 或 0 表示移回根目录/未分类）。 */
@Schema(description = "批量移动文件夹请求")
public record GisBatchMoveFolderRequest(
    @Schema(description = "待移动的数据集或图层 ID 列表") @NotEmpty(message = "待移动 ID 列表不能为空") List<Long> ids,
    @Schema(description = "目标文件夹 ID，传空或 0 表示移回根目录") Long folderId) {}
