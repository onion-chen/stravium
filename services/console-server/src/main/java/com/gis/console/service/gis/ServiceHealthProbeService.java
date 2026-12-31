package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PingStatusView;
import com.gis.console.entity.common.vo.ServiceHealthStatus;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** 控制面、GDAL 计算面与 Mapnik 出图面连通性探测服务。 */
@Service
public class ServiceHealthProbeService {

  private final String gdalHealthUrl;
  private final String mapnikHealthUrl;
  private final Duration timeout;
  private final HttpClient httpClient;

  public ServiceHealthProbeService(
      @Value("${app.services.gdal-health-url:http://127.0.0.1:9090/readyz}") String gdalHealthUrl,
      @Value("${app.services.mapnik-health-url:http://127.0.0.1:8082/readyz}")
          String mapnikHealthUrl,
      @Value("${app.services.probe-timeout-ms:1500}") long timeoutMs) {
    this.gdalHealthUrl = gdalHealthUrl;
    this.mapnikHealthUrl = mapnikHealthUrl;
    this.timeout = Duration.ofMillis(Math.max(200L, timeoutMs));
    this.httpClient = HttpClient.newBuilder().connectTimeout(this.timeout).build();
  }

  /** 并行探测控制面自身与下游 GDAL、Mapnik 服务状态。 */
  public PingStatusView checkAll() {
    CompletableFuture<ServiceHealthStatus> gdalFuture =
        CompletableFuture.supplyAsync(() -> probe(gdalHealthUrl));
    CompletableFuture<ServiceHealthStatus> mapnikFuture =
        CompletableFuture.supplyAsync(() -> probe(mapnikHealthUrl));

    Map<String, ServiceHealthStatus> services = new LinkedHashMap<>();
    services.put("console", ServiceHealthStatus.up(0L));
    services.put("gdal", gdalFuture.join());
    services.put("mapnik", mapnikFuture.join());
    return new PingStatusView(true, services);
  }

  private ServiceHealthStatus probe(String url) {
    if (url == null || url.isBlank()) {
      return ServiceHealthStatus.down(0L, "未配置探针地址");
    }
    long startNs = System.nanoTime();
    try {
      URI uri = URI.create(url.trim());
      String scheme = uri.getScheme();
      if (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme)) {
        return ServiceHealthStatus.down(0L, "探针地址协议无效");
      }
      HttpRequest request =
          HttpRequest.newBuilder(uri)
              .timeout(timeout)
              .GET()
              .header("Accept", "application/json")
              .build();
      HttpResponse<Void> response =
          httpClient.send(request, HttpResponse.BodyHandlers.discarding());
      long latencyMs = (System.nanoTime() - startNs) / 1_000_000L;
      int code = response.statusCode();
      if (code >= 200 && code < 300) {
        return ServiceHealthStatus.up(latencyMs);
      }
      return ServiceHealthStatus.down(latencyMs, "HTTP " + code);
    } catch (InterruptedException ex) {
      Thread.currentThread().interrupt();
      long latencyMs = (System.nanoTime() - startNs) / 1_000_000L;
      return ServiceHealthStatus.down(latencyMs, "探测被中断");
    } catch (IOException | IllegalArgumentException ex) {
      long latencyMs = (System.nanoTime() - startNs) / 1_000_000L;
      return ServiceHealthStatus.down(latencyMs, "服务不可达或超时");
    }
  }
}
