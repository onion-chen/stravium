package com.onion.codelab.storage;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/** 对象存储配置：通过 {@code app.storage.type} 在 local 与 s3（RustFS / Ceph RGW / OSS）间切换。 */
@Component
@ConfigurationProperties(prefix = "app.storage")
public class StorageProperties {

  /** 存储类型：local 或 s3。 */
  private String type = "local";

  /** S3 兼容对象存储连接与桶配置。 */
  private S3 s3 = new S3();

  public String getType() {
    return type;
  }

  public void setType(String type) {
    this.type = type;
  }

  public S3 getS3() {
    return s3;
  }

  public void setS3(S3 s3) {
    this.s3 = s3;
  }

  /** S3 配置项。 */
  public static class S3 {

    private String endpoint = "";
    private String region = "us-east-1";
    private String accessKey = "";
    private String secretKey = "";
    private boolean pathStyle = true;
    private String rawBucket = "gis-raw";
    private String cogBucket = "gis-cog";
    private String stylesBucket = "gis-styles";
    private String uploadsBucket = "gis-uploads";
    private String publicBaseUrl = "";

    public String getEndpoint() {
      return endpoint;
    }

    public void setEndpoint(String endpoint) {
      this.endpoint = endpoint;
    }

    public String getRegion() {
      return region;
    }

    public void setRegion(String region) {
      this.region = region;
    }

    public String getAccessKey() {
      return accessKey;
    }

    public void setAccessKey(String accessKey) {
      this.accessKey = accessKey;
    }

    public String getSecretKey() {
      return secretKey;
    }

    public void setSecretKey(String secretKey) {
      this.secretKey = secretKey;
    }

    public boolean isPathStyle() {
      return pathStyle;
    }

    public void setPathStyle(boolean pathStyle) {
      this.pathStyle = pathStyle;
    }

    public String getRawBucket() {
      return rawBucket;
    }

    public void setRawBucket(String rawBucket) {
      this.rawBucket = rawBucket;
    }

    public String getCogBucket() {
      return cogBucket;
    }

    public void setCogBucket(String cogBucket) {
      this.cogBucket = cogBucket;
    }

    public String getStylesBucket() {
      return stylesBucket;
    }

    public void setStylesBucket(String stylesBucket) {
      this.stylesBucket = stylesBucket;
    }

    public String getUploadsBucket() {
      return uploadsBucket;
    }

    public void setUploadsBucket(String uploadsBucket) {
      this.uploadsBucket = uploadsBucket;
    }

    public String getPublicBaseUrl() {
      return publicBaseUrl;
    }

    public void setPublicBaseUrl(String publicBaseUrl) {
      this.publicBaseUrl = publicBaseUrl;
    }
  }
}
