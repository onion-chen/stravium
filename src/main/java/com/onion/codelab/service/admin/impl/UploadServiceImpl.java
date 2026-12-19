package com.onion.codelab.service.admin.impl;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.vo.UploadResult;
import com.onion.codelab.service.admin.UploadService;
import com.onion.codelab.storage.LocalObjectStorageClient;
import com.onion.codelab.storage.ObjectStorageClient;
import com.onion.codelab.storage.StorageProperties;
import java.io.BufferedInputStream;
import java.io.IOException;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.util.unit.DataSize;
import org.springframework.web.multipart.MultipartFile;

/**
 * 图片上传业务：白名单类型 + 文件头魔数校验 + 大小限制 + UUID 重命名 + 统一对象存储抽象。
 *
 * <p>默认 local 模式下文件写入 UPLOAD_DIR，对外 URL 为 /uploads/&lt;uuid&gt;.&lt;ext&gt;；切换 s3 模式后写入 {@code
 * gis-uploads} 桶，可配合 {@code S3_PUBLIC_BASE_URL} 返回 CDN 或网关地址。
 */
@Service
public class UploadServiceImpl implements UploadService {

  /** 允许的 MIME 到落盘扩展名映射，同时起到白名单作用。 */
  private static final Map<String, String> ALLOWED_TYPES =
      Map.of(
          "image/jpeg", "jpg",
          "image/png", "png",
          "image/webp", "webp");

  private final ObjectStorageClient storageClient;
  private final String uploadsBucket;
  private final String publicBaseUrl;
  private final long maxSizeBytes;

  @Autowired
  public UploadServiceImpl(
      ObjectStorageClient storageClient,
      StorageProperties storageProperties,
      @Value("${app.upload.max-size:5MB}") DataSize maxSize) {
    this.storageClient = storageClient;
    this.uploadsBucket = storageProperties.getS3().getUploadsBucket();
    String base = storageProperties.getS3().getPublicBaseUrl();
    this.publicBaseUrl =
        "s3".equalsIgnoreCase(storageProperties.getType()) && base != null && !base.isBlank()
            ? stripTrailingSlash(base.trim())
            : "/uploads";
    this.maxSizeBytes = maxSize.toBytes();
  }

  /** 兼容旧构造器：供本地单测直接使用临时目录。 */
  UploadServiceImpl(String uploadDir, DataSize maxSize) {
    this.uploadsBucket = "gis-uploads";
    this.storageClient = new LocalObjectStorageClient(uploadDir, this.uploadsBucket);
    this.publicBaseUrl = "/uploads";
    this.maxSizeBytes = maxSize.toBytes();
  }

  /** 校验并保存图片，返回可直接访问的 URL。 */
  @Override
  public UploadResult store(MultipartFile file) throws IOException {
    if (file == null || file.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "文件不能为空");
    }
    // 先校验大小，避免把超大文件读入内存
    if (file.getSize() > maxSizeBytes) {
      throw new BizException(ErrorCode.PAYLOAD_TOO_LARGE, "图片大小不能超过 " + maxSizeBytes + " 字节");
    }
    String contentType = normalizeContentType(file.getContentType());
    String extension = ALLOWED_TYPES.get(contentType);
    if (extension == null) {
      throw new BizException(ErrorCode.UNSUPPORTED_MEDIA_TYPE, "仅支持 jpg/png/webp 图片");
    }

    String filename = UUID.randomUUID().toString().replace("-", "") + "." + extension;
    try (BufferedInputStream input = new BufferedInputStream(file.getInputStream())) {
      // 校验文件头魔数，防止伪造 Content-Type 上传非图片文件
      input.mark(16);
      byte[] header = input.readNBytes(12);
      input.reset();
      String detected = detectImageType(header);
      if (detected == null || !detected.equals(contentType)) {
        throw new BizException(ErrorCode.UNSUPPORTED_MEDIA_TYPE, "文件内容与声明类型不符");
      }
      storageClient.putObject(uploadsBucket, filename, input, file.getSize(), contentType);
    }
    return new UploadResult(publicBaseUrl + "/" + filename);
  }

  /** 按文件头魔数识别 JPEG / PNG / WebP，不匹配返回 null。 */
  private static String detectImageType(byte[] header) {
    if (header.length >= 3
        && (header[0] & 0xFF) == 0xFF
        && (header[1] & 0xFF) == 0xD8
        && (header[2] & 0xFF) == 0xFF) {
      return "image/jpeg";
    }
    if (header.length >= 8
        && (header[0] & 0xFF) == 0x89
        && header[1] == 0x50
        && header[2] == 0x4E
        && header[3] == 0x47
        && header[4] == 0x0D
        && header[5] == 0x0A
        && header[6] == 0x1A
        && header[7] == 0x0A) {
      return "image/png";
    }
    if (header.length >= 12
        && header[0] == 'R'
        && header[1] == 'I'
        && header[2] == 'F'
        && header[3] == 'F'
        && header[8] == 'W'
        && header[9] == 'E'
        && header[10] == 'B'
        && header[11] == 'P') {
      return "image/webp";
    }
    return null;
  }

  /** 去掉 MIME 参数并统一小写，例如 "image/PNG; charset=binary" 归一为 "image/png"。 */
  private static String normalizeContentType(String contentType) {
    if (contentType == null) {
      return "";
    }
    int separator = contentType.indexOf(';');
    String base = separator < 0 ? contentType : contentType.substring(0, separator);
    return base.trim().toLowerCase(Locale.ROOT);
  }

  private static String stripTrailingSlash(String url) {
    return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
  }
}
