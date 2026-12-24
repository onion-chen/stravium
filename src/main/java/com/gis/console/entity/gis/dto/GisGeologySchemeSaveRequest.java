package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.List;

/** 新建或更新地质配色方案请求。 */
public record GisGeologySchemeSaveRequest(
    @NotBlank(message = "方案名称不能为空") @Size(max = 128, message = "方案名称长度不能超过 128") String name,
    @Size(max = 1000, message = "方案说明长度不能超过 1000") String description,
    Boolean isDefault,
    @NotNull(message = "rules 不能为空") List<GisGeologySchemeRule> rules) {}
