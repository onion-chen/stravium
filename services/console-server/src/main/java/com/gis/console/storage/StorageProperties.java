package com.gis.console.storage;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/** 对象存储配置：在 local 与 s3（RustFS / Ceph RGW / OSS）间切换。 */
@Component
@ConfigurationProperties(prefix = "app.storage")
public class StorageProperties {

  private String type = "local";
  private String localDir = "./data/storage";
  private S3 s3 = new S3();

  public String getType() {
    return type;
  }

  public void setType(String type) {
    this.type = type;
  }

  public String getLocalDir() {
    return localDir;
  }

  public void setLocalDir(String localDir) {
    this.localDir = localDir;
  }

  public S3 getS3() {
    return s3;
  }

  public void setS3(S3 s3) {
    this.s3 = s3;
  }

  /** RustFS / S3 兼容桶与连接配置。 */
  public static class S3 {

    private String endpoint = "";

    /** 浏览器访问对象存储的对外端点（用于生成预签名直传/下载地址）；为空时回退 {@link #endpoint}。 */
    private String publicEndpoint = "";

    private String region = "us-east-1";
    private String accessKey = "";
    private String secretKey = "";
    private boolean pathStyle = true;
    private String rawBucket = "gis-raw";
    private String cogBucket = "gis-cog";
    private String terrainBucket = "gis-terrain";
    private String modelsBucket = "gis-models";
    private String gravityBucket = "gis-cog";
    private String stylesBucket = "gis-styles";

    public String getEndpoint() {
      return endpoint;
    }

    public void setEndpoint(String endpoint) {
      this.endpoint = endpoint;
    }

    public String getPublicEndpoint() {
      return publicEndpoint;
    }

    public void setPublicEndpoint(String publicEndpoint) {
      this.publicEndpoint = publicEndpoint;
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

    public String getTerrainBucket() {
      return terrainBucket;
    }

    public void setTerrainBucket(String terrainBucket) {
      this.terrainBucket = terrainBucket;
    }

    public String getModelsBucket() {
      return modelsBucket;
    }

    public void setModelsBucket(String modelsBucket) {
      this.modelsBucket = modelsBucket;
    }

    public String getGravityBucket() {
      return gravityBucket;
    }

    public void setGravityBucket(String gravityBucket) {
      this.gravityBucket = gravityBucket;
    }

    public String getStylesBucket() {
      return stylesBucket;
    }

    public void setStylesBucket(String stylesBucket) {
      this.stylesBucket = stylesBucket;
    }
  }
}
