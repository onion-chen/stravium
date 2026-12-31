package com.gis.console.entity.gis.vo;

/** 预签名 PUT 上传响应。 */
public record GisPresignUploadResponse(String rawKey, String uploadUrl, long expiresInSeconds) {}
