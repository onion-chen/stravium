package com.gis.console.entity.gis.vo;

/** 数据集文件下载地址响应：支持对象存储直链（presigned）与后端代理流（proxy）两种模式。 */
public record GisDatasetDownloadUrlResponse(
    String downloadUrl, String filename, long expiresInSeconds, Long fileSizeBytes, String mode) {}
