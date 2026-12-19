package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
/** 健康探针接口：用于连通性与统一响应格式校验。 */
public class PingController {

  @GetMapping("/ping")
  public ApiResponse<Map<String, Object>> ping() {
    return ApiResponse.ok(Map.of("pong", true));
  }
}
