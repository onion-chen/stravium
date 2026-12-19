package com.onion.codelab;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.onion.codelab.common.GlobalExceptionHandler;
import com.onion.codelab.common.TraceIdFilter;
import com.onion.codelab.controller.open.PingController;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class ApiEnvelopeTest {

  private final MockMvc mvc =
      MockMvcBuilders.standaloneSetup(new PingController())
          .setControllerAdvice(new GlobalExceptionHandler())
          .addFilters(new TraceIdFilter())
          .build();

  @Test
  void pingReturnsUnifiedEnvelopeAndTraceId() throws Exception {
    mvc.perform(get("/api/v1/ping"))
        .andExpect(status().isOk())
        .andExpect(header().exists("X-Trace-Id"))
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.message").value("ok"))
        .andExpect(jsonPath("$.data.pong").value(true))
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
