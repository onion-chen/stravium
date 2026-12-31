package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.time.OffsetDateTime;
import java.util.List;

/** 更新 API Key 基本信息与服务/文件夹授权范围请求。 */
@Schema(description = "更新访问密钥请求")
public record GisApiKeyUpdateRequest(
    @Schema(description = "访问密钥名称")
        @NotBlank(message = "名称不能为空")
        @Size(max = 120, message = "名称长度不能超过 120")
        String name,
    @Schema(description = "权限范围说明，逗号分隔，可选") @Size(max = 255, message = "scopes 长度不能超过 255")
        String scopes,
    @Schema(description = "过期时间（ISO-8601），不传表示长期有效") OffsetDateTime expiresAt,
    @Schema(description = "是否授权访问全部图层服务") Boolean allLayers,
    @Schema(description = "授权访问的图层 ID 列表") List<Long> layerIds,
    @Schema(description = "授权访问的文件夹 ID 列表（含其下图层）") List<Long> folderIds) {}
