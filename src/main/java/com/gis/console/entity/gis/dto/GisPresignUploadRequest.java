package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 签发大文件预签名 PUT 上传地址请求。 */
@Schema(description = "申请直传预签名地址请求")
public record GisPresignUploadRequest(
    @Schema(description = "待上传的原始文件名")
        @NotBlank(message = "文件名不能为空")
        @Size(max = 200, message = "文件名长度不能超过 200")
        String filename,
    @Schema(description = "文件 MIME 类型，如 application/octet-stream")
        @Size(max = 120, message = "contentType 长度不能超过 120")
        String contentType) {}
