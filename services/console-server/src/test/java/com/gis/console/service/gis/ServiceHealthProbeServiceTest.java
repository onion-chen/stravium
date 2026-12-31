package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;

import com.gis.console.entity.common.vo.PingStatusView;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;

class ServiceHealthProbeServiceTest {

  @Test
  void probesGdalAndMapnikStatusesInSingleCall() throws IOException {
    HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext(
        "/gdal/readyz",
        exchange -> {
          byte[] body = "{\"status\":\"ready\"}".getBytes(StandardCharsets.UTF_8);
          exchange.sendResponseHeaders(200, body.length);
          exchange.getResponseBody().write(body);
          exchange.close();
        });
    server.createContext(
        "/mapnik/readyz",
        exchange -> {
          byte[] body = "{\"status\":\"error\"}".getBytes(StandardCharsets.UTF_8);
          exchange.sendResponseHeaders(503, body.length);
          exchange.getResponseBody().write(body);
          exchange.close();
        });
    server.start();
    try {
      int port = server.getAddress().getPort();
      ServiceHealthProbeService service =
          new ServiceHealthProbeService(
              "http://127.0.0.1:" + port + "/gdal/readyz",
              "http://127.0.0.1:" + port + "/mapnik/readyz",
              1000L);
      PingStatusView view = service.checkAll();

      assertThat(view.pong()).isTrue();
      assertThat(view.services().get("console").online()).isTrue();
      assertThat(view.services().get("console").status()).isEqualTo("up");
      assertThat(view.services().get("gdal").online()).isTrue();
      assertThat(view.services().get("gdal").status()).isEqualTo("up");
      assertThat(view.services().get("mapnik").online()).isFalse();
      assertThat(view.services().get("mapnik").status()).isEqualTo("down");
      assertThat(view.services().get("mapnik").error()).isEqualTo("HTTP 503");
    } finally {
      server.stop(0);
    }
  }
}
