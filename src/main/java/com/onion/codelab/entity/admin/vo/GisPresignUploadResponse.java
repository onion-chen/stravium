package com.onion.codelab.entity.admin.vo;

/** 预签名 PUT 上传响应。 */
public record GisPresignUploadResponse(String rawKey, String uploadUrl, long expiresInSeconds) {}
