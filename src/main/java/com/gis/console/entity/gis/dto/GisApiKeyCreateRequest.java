package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.time.OffsetDateTime;
import java.util.List;

/** 签发 API Key 请求。 */
public record GisApiKeyCreateRequest(
    @NotBlank(message = "名称不能为空") @Size(max = 120, message = "名称长度不能超过 120") String name,
    @Size(max = 255, message = "scopes 长度不能超过 255") String scopes,
    OffsetDateTime expiresAt,
    Boolean allLayers,
    List<Long> layerIds,
    List<Long> folderIds) {}
