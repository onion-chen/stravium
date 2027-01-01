package com.gis.console.storage;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URI;
import java.time.Duration;
import org.junit.jupiter.api.Test;

/** S3 预签名地址端点选择测试。 */
class S3ObjectStorageClientTest {

  private static StorageProperties properties(String endpoint, String publicEndpoint) {
    StorageProperties properties = new StorageProperties();
    properties.getS3().setEndpoint(endpoint);
    properties.getS3().setPublicEndpoint(publicEndpoint);
    properties.getS3().setRegion("us-east-1");
    properties.getS3().setAccessKey("test-access");
    properties.getS3().setSecretKey("test-secret");
    properties.getS3().setPathStyle(true);
    return properties;
  }

  @Test
  void presignUsesPublicEndpointWhenConfigured() {
    S3ObjectStorageClient client =
        new S3ObjectStorageClient(properties("http://rustfs:9000", "http://127.0.0.1:9000"));

    URI upload =
        URI.create(
            client.presignPutUrl(
                "gis-raw", "raw/test.geojson", "application/octet-stream", Duration.ofMinutes(15)));
    URI download =
        URI.create(
            client.presignGetUrl("gis-raw", "raw/test.geojson", null, Duration.ofMinutes(15)));

    assertThat(upload.getHost()).isEqualTo("127.0.0.1");
    assertThat(upload.getPort()).isEqualTo(9000);
    assertThat(upload.getPath()).isEqualTo("/gis-raw/raw/test.geojson");
    assertThat(upload.getQuery()).contains("X-Amz-Signature");
    assertThat(download.getHost()).isEqualTo("127.0.0.1");
    assertThat(download.getPort()).isEqualTo(9000);
  }

  @Test
  void presignFallsBackToEndpointWhenPublicEndpointBlank() {
    S3ObjectStorageClient client =
        new S3ObjectStorageClient(properties("http://127.0.0.1:9000", ""));

    URI upload =
        URI.create(
            client.presignPutUrl(
                "gis-raw", "raw/test.geojson", "application/octet-stream", Duration.ofMinutes(15)));

    assertThat(upload.getHost()).isEqualTo("127.0.0.1");
    assertThat(upload.getPort()).isEqualTo(9000);
  }
}
