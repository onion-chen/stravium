package com.gis.console.storage;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import jakarta.annotation.PreDestroy;
import java.io.InputStream;
import java.net.URI;
import java.time.Duration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3ClientBuilder;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.NoSuchKeyException;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import software.amazon.awssdk.services.s3.presigner.model.GetObjectPresignRequest;
import software.amazon.awssdk.services.s3.presigner.model.PutObjectPresignRequest;

/** 标准 S3 协议对象存储实现（{@code app.storage.type=s3}），默认对接 RustFS。 */
@Component
@ConditionalOnProperty(name = "app.storage.type", havingValue = "s3")
public class S3ObjectStorageClient implements ObjectStorageClient {

  private static final Logger log = LoggerFactory.getLogger(S3ObjectStorageClient.class);

  private final S3Client s3Client;
  private final S3Presigner s3Presigner;

  public S3ObjectStorageClient(StorageProperties properties) {
    StorageProperties.S3 s3 = properties.getS3();
    StaticCredentialsProvider credentials =
        StaticCredentialsProvider.create(
            AwsBasicCredentials.create(s3.getAccessKey(), s3.getSecretKey()));
    Region region = Region.of(s3.getRegion());
    S3Configuration s3Config =
        S3Configuration.builder().pathStyleAccessEnabled(s3.isPathStyle()).build();

    S3ClientBuilder clientBuilder =
        S3Client.builder()
            .region(region)
            .credentialsProvider(credentials)
            .serviceConfiguration(s3Config);
    S3Presigner.Builder presignerBuilder =
        S3Presigner.builder()
            .region(region)
            .credentialsProvider(credentials)
            .serviceConfiguration(s3Config);
    String endpoint = s3.getEndpoint() == null ? "" : s3.getEndpoint().trim();
    if (!endpoint.isEmpty()) {
      clientBuilder.endpointOverride(URI.create(endpoint));
    }
    String publicEndpoint = s3.getPublicEndpoint() == null ? "" : s3.getPublicEndpoint().trim();
    String presignEndpoint = publicEndpoint.isEmpty() ? endpoint : publicEndpoint;
    if (!presignEndpoint.isEmpty()) {
      presignerBuilder.endpointOverride(URI.create(presignEndpoint));
    }
    this.s3Client = clientBuilder.build();
    this.s3Presigner = presignerBuilder.build();
  }

  @Override
  public void putObject(
      String bucket, String key, InputStream content, long contentLength, String contentType) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    PutObjectRequest.Builder request = PutObjectRequest.builder().bucket(bucket).key(safeKey);
    if (contentType != null && !contentType.isBlank()) {
      request.contentType(contentType);
    }
    s3Client.putObject(request.build(), RequestBody.fromInputStream(content, contentLength));
  }

  @Override
  public InputStream getObject(String bucket, String key) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    try {
      return s3Client.getObject(GetObjectRequest.builder().bucket(bucket).key(safeKey).build());
    } catch (NoSuchKeyException ex) {
      throw new BizException(ErrorCode.NOT_FOUND, "对象不存在");
    }
  }

  @Override
  public void deleteObject(String bucket, String key) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    try {
      s3Client.deleteObject(DeleteObjectRequest.builder().bucket(bucket).key(safeKey).build());
    } catch (RuntimeException ex) {
      log.warn("删除 S3 对象失败 bucket={} key={}", bucket, safeKey, ex);
    }
  }

  @Override
  public String presignPutUrl(String bucket, String key, String contentType, Duration ttl) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    PutObjectRequest.Builder putRequest = PutObjectRequest.builder().bucket(bucket).key(safeKey);
    if (contentType != null && !contentType.isBlank()) {
      putRequest.contentType(contentType);
    }
    PutObjectPresignRequest presignRequest =
        PutObjectPresignRequest.builder()
            .signatureDuration(ttl)
            .putObjectRequest(putRequest.build())
            .build();
    return s3Presigner.presignPutObject(presignRequest).url().toString();
  }

  @Override
  public boolean supportsPresign() {
    return true;
  }

  @Override
  public String presignGetUrl(String bucket, String key, String contentDisposition, Duration ttl) {
    String safeKey = ObjectStorageClient.validateRelativeKey(key);
    GetObjectRequest.Builder getRequest = GetObjectRequest.builder().bucket(bucket).key(safeKey);
    if (contentDisposition != null && !contentDisposition.isBlank()) {
      getRequest.responseContentDisposition(contentDisposition);
    }
    GetObjectPresignRequest presignRequest =
        GetObjectPresignRequest.builder()
            .signatureDuration(ttl)
            .getObjectRequest(getRequest.build())
            .build();
    return s3Presigner.presignGetObject(presignRequest).url().toString();
  }

  @PreDestroy
  void close() {
    s3Presigner.close();
    s3Client.close();
  }
}
