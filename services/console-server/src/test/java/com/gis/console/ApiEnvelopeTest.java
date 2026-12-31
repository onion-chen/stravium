package com.gis.console;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.gis.console.common.GlobalExceptionHandler;
import com.gis.console.common.TraceIdFilter;
import com.gis.console.controller.open.PingController;
import com.gis.console.entity.common.vo.PingStatusView;
import com.gis.console.entity.common.vo.ServiceHealthStatus;
import com.gis.console.service.gis.ServiceHealthProbeService;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class ApiEnvelopeTest {

  private final ServiceHealthProbeService probeService = createStubProbeService();

  private final MockMvc mvc =
      MockMvcBuilders.standaloneSetup(new PingController(probeService))
          .setControllerAdvice(new GlobalExceptionHandler())
          .addFilters(new TraceIdFilter())
          .build();

  private static ServiceHealthProbeService createStubProbeService() {
    ServiceHealthProbeService service = mock(ServiceHealthProbeService.class);
    when(service.checkAll())
        .thenReturn(
            new PingStatusView(
                true,
                Map.of(
                    "console", ServiceHealthStatus.up(0L),
                    "gdal", ServiceHealthStatus.up(3L),
                    "mapnik", ServiceHealthStatus.down(5L, "HTTP 503"))));
    return service;
  }

  @Test
  void pingReturnsUnifiedEnvelopeAndTraceId() throws Exception {
    mvc.perform(get("/api/v1/ping"))
        .andExpect(status().isOk())
        .andExpect(header().exists("X-Trace-Id"))
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.message").value("ok"))
        .andExpect(jsonPath("$.data.pong").value(true))
        .andExpect(jsonPath("$.data.services.console.online").value(true))
        .andExpect(jsonPath("$.data.services.gdal.online").value(true))
        .andExpect(jsonPath("$.data.services.mapnik.online").value(false))
        .andExpect(jsonPath("$.data.services.mapnik.error").value("HTTP 503"))
        .andExpect(jsonPath("$.traceId").isNotEmpty());
  }

  @Test
  void validTraceIdHeaderIsPropagated() throws Exception {
    mvc.perform(get("/api/v1/ping").header("X-Trace-Id", "abc-123"))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Trace-Id", "abc-123"))
        .andExpect(jsonPath("$.traceId").value("abc-123"));
  }

  @Test
  void invalidTraceIdHeaderIsReplacedWithUuid() throws Exception {
    String returned =
        mvc.perform(get("/api/v1/ping").header("X-Trace-Id", "bad id<script>"))
            .andExpect(status().isOk())
            .andReturn()
            .getResponse()
            .getHeader("X-Trace-Id");
    assertThat(returned)
        .isNotEqualTo("bad id<script>")
        .matches("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$");
  }
}
