package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import java.util.List;

/** 探测影像文件原始坐标系请求。 */
@Schema(description = "探测影像文件原始坐标系请求")
public record ToolboxInspectCrsRequest(
    @Schema(description = "相对于数据工作目录的影像文件或文件夹路径列表，最多 64 项")
        @NotEmpty(message = "请先选择要探测的影像文件或文件夹")
        @Size(max = 64, message = "一次最多探测 64 个路径")
        List<String> paths) {}
