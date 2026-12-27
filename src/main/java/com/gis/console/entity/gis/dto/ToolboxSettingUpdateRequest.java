package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 更新工具箱数据工作目录配置请求。 */
@Schema(description = "更新工具箱数据工作目录配置请求")
public record ToolboxSettingUpdateRequest(
    @Schema(description = "用户指定的数据工作根目录（绝对路径），后续输入与产出均限制在该目录内")
        @NotBlank(message = "数据目录不能为空")
        @Size(max = 500, message = "数据目录路径长度不能超过 500")
        String dataDir,
    @Schema(description = "保存时是否自动创建标准子目录结构（inputs、outputs 各分类目录与 .tmp），默认 true")
        Boolean autoCreateSubdirs) {}
