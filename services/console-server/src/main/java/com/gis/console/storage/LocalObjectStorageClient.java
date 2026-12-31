package com.gis.console.storage;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 本地目录对象存储实现（{@code app.storage.type=local}），按 {@code <localDir>/<bucket>/<key>} 落盘。 */
@Component
@ConditionalOnProperty(name = "app.storage.type", havingValue = "local", matchIfMissing = true)
public class LocalObjectStorageClient implements ObjectStorageClient {

  private static final Logger log = LoggerFactory.getLogger(LocalObjectStorageClient.class);

  private final Path baseDir;

  @Autowired
  public LocalObjectStorageClient(StorageProperties storageProperties) {
    this(storageProperties.getLocalDir());
  }

  public LocalObjectStorageClient(String localDir) {
    this.baseDir = Path.of(localDir).toAbsolutePath().normalize();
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

  @Override
  public String presignGetUrl(String bucket, String key, String contentDisposition, Duration ttl) {
    throw new BizException(ErrorCode.VALIDATION, "当前存储模式不支持直链下载");
  }

  private Path resolveTarget(String bucket, String key) {
    String safeBucket = ObjectStorageClient.validateRelativeKey(bucket);
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    Path root = baseDir.resolve(safeBucket).normalize();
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
