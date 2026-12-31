package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 新建逻辑文件夹请求。 */
@Schema(description = "新建文件夹请求")
public record GisFolderCreateRequest(
    @Schema(description = "目录作用域：dataset 数据集目录或 layer 图层目录")
        @NotBlank(message = "scope 不能为空")
        @Pattern(regexp = "^(dataset|layer)$", message = "scope 仅支持 dataset 或 layer")
        String scope,
    @Schema(description = "父文件夹 ID，不传表示创建在根目录") Long parentId,
    @Schema(description = "文件夹名称")
        @NotBlank(message = "文件夹名称不能为空")
        @Size(max = 120, message = "文件夹名称长度不能超过 120")
        String name,
    @Schema(description = "同级排序序号，越小越靠前") Integer sortOrder) {}
