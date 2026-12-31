package com.gis.console.storage;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.util.Locale;

/** 统一对象存储客户端抽象：屏蔽本地目录与标准 S3 协议（RustFS / Ceph RGW / OSS）差异。 */
public interface ObjectStorageClient {

  void putObject(
      String bucket, String key, InputStream content, long contentLength, String contentType)
      throws IOException;

  InputStream getObject(String bucket, String key) throws IOException;

  void deleteObject(String bucket, String key);

  String presignPutUrl(String bucket, String key, String contentType, Duration ttl);

  /** 当前存储实现是否支持预签名直传/直链下载。 */
  default boolean supportsPresign() {
    return false;
  }

  /** 生成预签名 GET 下载地址（可通过 {@code contentDisposition} 指定浏览器下载文件名）。 */
  String presignGetUrl(String bucket, String key, String contentDisposition, Duration ttl);

  /** 校验相对对象 Key 合法性：禁止绝对路径、路径穿越与 GDAL 虚拟文件系统前缀。 */
  static String validateRelativeKey(String key) {
    if (key == null || key.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "对象 Key 不能为空");
    }
    String normalized = key.trim();
    if (normalized.startsWith("/")
        || normalized.startsWith("\\")
        || normalized.contains("..")
        || normalized.contains("\\")
        || normalized.contains("\0")
        || normalized.contains("://")) {
      throw new BizException(ErrorCode.VALIDATION, "非法的对象 Key");
    }
    String lower = normalized.toLowerCase(Locale.ROOT);
    if (lower.startsWith("/vsi") || lower.contains("vsicurl") || lower.contains("vsis3")) {
      throw new BizException(ErrorCode.VALIDATION, "禁止使用虚拟文件系统路径");
    }
    return normalized;
  }
}
