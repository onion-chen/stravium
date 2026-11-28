package com.onion.codelab.service.admin.impl;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.vo.UploadResult;
import com.onion.codelab.service.admin.UploadService;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.util.unit.DataSize;
import org.springframework.web.multipart.MultipartFile;

/**
 * 图片上传业务：白名单类型 + 大小限制 + UUID 重命名 + 目录隔离。
 *
 * <p>落盘目录来自 UPLOAD_DIR（默认 ./uploads），对外 URL 固定为 /uploads/&lt;uuid&gt;.&lt;ext&gt;， 由 WebMvcConfig
 * 把该前缀映射到同一目录。
 */
@Service
public class UploadServiceImpl implements UploadService {

  /** 允许的 MIME 到落盘扩展名映射，同时起到白名单作用。 */
  private static final Map<String, String> ALLOWED_TYPES =
      Map.of(
          "image/jpeg", "jpg",
          "image/png", "png",
          "image/webp", "webp");

  private final Path uploadDir;
  private final long maxSizeBytes;

  public UploadServiceImpl(
      @Value("${app.upload.dir:./uploads}") String uploadDir,
      @Value("${app.upload.max-size:5MB}") DataSize maxSize) {
    this.uploadDir = Path.of(uploadDir).toAbsolutePath().normalize();
    this.maxSizeBytes = maxSize.toBytes();
  }

  /** 校验并保存图片，返回可直接访问的相对 URL。 */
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

    Files.createDirectories(uploadDir);
    String filename = UUID.randomUUID().toString().replace("-", "") + "." + extension;
    Path target = uploadDir.resolve(filename);
    // 防御路径穿越：最终路径必须仍落在上传目录内
    if (!target.normalize().startsWith(uploadDir)) {
      throw new BizException(ErrorCode.VALIDATION, "非法的文件名");
    }
    try (InputStream input = file.getInputStream()) {
      Files.copy(input, target, StandardCopyOption.REPLACE_EXISTING);
    }
    return new UploadResult("/uploads/" + filename);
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
}
