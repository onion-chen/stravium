package com.onion.codelab.storage;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/**
 * 本地目录对象存储实现（{@code app.storage.type=local}）。
 *
 * <p>当 bucket 为 {@code uploads-bucket} 时直接写入 {@code uploadDir/<key>}，与现有 {@code /uploads/**}
 * 静态映射完全兼容；其余 bucket 写入 {@code uploadDir/<bucket>/<key>}。
 */
@Component
@ConditionalOnProperty(name = "app.storage.type", havingValue = "local", matchIfMissing = true)
public class LocalObjectStorageClient implements ObjectStorageClient {

  private static final Logger log = LoggerFactory.getLogger(LocalObjectStorageClient.class);

  private final Path baseDir;
  private final String uploadsBucket;

  @Autowired
  public LocalObjectStorageClient(
      @Value("${app.upload.dir:./uploads}") String uploadDir, StorageProperties storageProperties) {
    this(uploadDir, storageProperties.getS3().getUploadsBucket());
  }

  /** 便于单元测试直接构造本地存储客户端。 */
  public LocalObjectStorageClient(String uploadDir, String uploadsBucket) {
    this.baseDir = Path.of(uploadDir).toAbsolutePath().normalize();
    this.uploadsBucket = uploadsBucket;
  }

  @Override
  public void putObject(
      String bucket, String key, InputStream content, long contentLength, String contentType)
      throws IOException {
    Path target = resolveTarget(bucket, key);
    Files.createDirectories(target.getParent());
    Files.copy(content, target, StandardCopyOption.REPLACE_EXISTING);
  }

  @Override
  public InputStream getObject(String bucket, String key) throws IOException {
    Path target = resolveTarget(bucket, key);
    if (!Files.exists(target)) {
      throw new BizException(ErrorCode.NOT_FOUND, "对象不存在");
    }
    return Files.newInputStream(target);
  }

  @Override
  public void deleteObject(String bucket, String key) {
    try {
      Files.deleteIfExists(resolveTarget(bucket, key));
    } catch (IOException ex) {
      log.warn("删除本地对象失败 bucket={} key={}", bucket, key, ex);
    }
  }

  @Override
  public String presignPutUrl(String bucket, String key, String contentType, Duration ttl) {
    throw new BizException(ErrorCode.VALIDATION, "本地存储模式不支持预签名上传");
  }

  /** 解析并校验目标路径，确保不逃逸出根目录。 */
  private Path resolveTarget(String bucket, String key) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    Path root =
        (bucket != null && bucket.equals(uploadsBucket))
            ? baseDir
            : baseDir.resolve(ObjectStorageClient.validateRelativeKey(bucket)).normalize();
    if (!root.startsWith(baseDir)) {
      throw new BizException(ErrorCode.VALIDATION, "非法的存储桶名");
    }
    Path target = root.resolve(safeKey).normalize();
    if (!target.startsWith(root)) {
      throw new BizException(ErrorCode.VALIDATION, "非法的对象路径");
    }
    return target;
  }
}
