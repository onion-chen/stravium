package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 新建逻辑文件夹请求。 */
public record GisFolderCreateRequest(
    @NotBlank(message = "scope 不能为空")
        @Pattern(regexp = "^(dataset|layer)$", message = "scope 仅支持 dataset 或 layer")
        String scope,
    Long parentId,
    @NotBlank(message = "文件夹名称不能为空") @Size(max = 120, message = "文件夹名称长度不能超过 120") String name,
    Integer sortOrder) {}
