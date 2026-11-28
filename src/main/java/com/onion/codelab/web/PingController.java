package com.onion.codelab.web;

import com.onion.codelab.common.ApiResponse;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
public class PingController {

  @GetMapping("/ping")
  public ApiResponse<Map<String, Object>> ping() {
    return ApiResponse.ok(Map.of("pong", true));
  }
}
