package com.onion.codelab.storage;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.util.Locale;

/**
 * 统一对象存储客户端抽象：屏蔽本地磁盘与 S3 协议（RustFS / Ceph RGW / OSS）差异。
 *
 * <p>数据库内仅存储相对对象 Key，禁止写入宿主绝对路径。
 */
public interface ObjectStorageClient {

  /** 写入对象。 */
  void putObject(
      String bucket, String key, InputStream content, long contentLength, String contentType)
      throws IOException;

  /** 读取对象流，调用方负责关闭。 */
  InputStream getObject(String bucket, String key) throws IOException;

  /** 删除对象（对象不存在时幂等忽略）。 */
  void deleteObject(String bucket, String key);

  /** 生成预签名 PUT 上传地址，供大文件客户端直传。 */
  String presignPutUrl(String bucket, String key, String contentType, Duration ttl);

  /** 校验相对对象 Key 合法性：禁止空值、绝对路径、路径穿越与 GDAL 虚拟文件系统前缀。 */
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
