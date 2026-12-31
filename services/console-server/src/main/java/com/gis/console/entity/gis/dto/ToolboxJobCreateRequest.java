package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.util.List;
import java.util.Map;

/** 提交数据处理工具箱任务请求。 */
@Schema(description = "提交数据处理工具箱任务请求")
public record ToolboxJobCreateRequest(
    @Schema(description = "工具编码，须为工具目录返回的 toolType，例如 toolbox_white_model_3dtiles")
        @NotBlank(message = "请选择要执行的工具")
        @Size(max = 40, message = "工具编码长度不能超过 40")
        String toolType,
    @Schema(description = "自定义任务名称，留空时自动生成") @Size(max = 160, message = "任务名称长度不能超过 160")
        String taskName,
    @Schema(description = "输入来源模式：workspace（数据目录文件/文件夹）或 dataset（平台已有数据集）")
        @NotBlank(message = "请选择输入来源")
        String inputMode,
    @Schema(description = "单输入相对路径（相对于数据工作目录），当 inputMode=workspace 时使用")
        @Size(max = 500, message = "输入路径长度不能超过 500")
        String inputPath,
    @Schema(description = "多输入相对路径列表（相对于数据工作目录），适用于合并与镶嵌类工具") List<String> inputPaths,
    @Schema(description = "平台已有数据集 ID，当 inputMode=dataset 时必填") Long datasetId,
    @Schema(description = "自定义输出子目录名（位于 outputs/<分类>/ 下），留空按时间戳与任务名自动生成")
        @Size(max = 200, message = "输出子目录名长度不能超过 200")
        String outputSubdir,
    @Schema(description = "完成后是否同时注册为平台数据集以便预览与发布，默认 false") Boolean registerAsDataset,
    @Schema(description = "工具专属参数对象，可选值与默认值见工具目录接口") Map<String, Object> params) {}
