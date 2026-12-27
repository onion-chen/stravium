package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 在工具箱数据工作目录内新建子目录请求。 */
@Schema(description = "在工具箱数据工作目录内新建子目录请求")
public record ToolboxMkdirRequest(
    @Schema(description = "相对于数据工作目录的新目录路径，例如 inputs/buildings，禁止包含 ..")
        @NotBlank(message = "目录路径不能为空")
        @Size(max = 400, message = "目录路径长度不能超过 400")
        String path) {}
