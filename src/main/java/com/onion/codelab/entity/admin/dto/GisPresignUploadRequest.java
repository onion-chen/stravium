package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 签发大文件预签名 PUT 上传地址请求。 */
public record GisPresignUploadRequest(
    @NotBlank(message = "文件名不能为空") @Size(max = 200, message = "文件名长度不能超过 200") String filename,
    @Size(max = 120, message = "contentType 长度不能超过 120") String contentType) {}
