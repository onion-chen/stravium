package com.onion.codelab.web.auth;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.auth.dto.LoginRequest;
import com.onion.codelab.entity.auth.vo.LoginResponse;
import com.onion.codelab.entity.auth.vo.MeResponse;
import com.onion.codelab.service.auth.AuthService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 鉴权接口：登录签发令牌，/me 返回当前管理员。 */
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

  private final AuthService authService;

  public AuthController(AuthService authService) {
    this.authService = authService;
  }

  /** 登录：同 IP 连续失败 5 次/分钟返回 42901。 */
  @PostMapping("/login")
  public ApiResponse<LoginResponse> login(
      @Valid @RequestBody LoginRequest request, HttpServletRequest servletRequest) {
    return ApiResponse.ok(
        authService.login(request.getUsername(), request.getPassword(), clientIp(servletRequest)));
  }

  /** 当前管理员：用户名取自令牌 subject，令牌无效时由安全链返回 40101。 */
  @GetMapping("/me")
  public ApiResponse<MeResponse> me(Authentication authentication) {
    return ApiResponse.ok(authService.me(authentication.getName()));
  }

  /** 取客户端 IP：优先反向代理透传的 X-Forwarded-For 首段，否则用连接地址。 */
  private static String clientIp(HttpServletRequest request) {
    String forwarded = request.getHeader("X-Forwarded-For");
    if (forwarded != null && !forwarded.isBlank()) {
      // 多级代理时首段为真实客户端
      int comma = forwarded.indexOf(',');
      return (comma < 0 ? forwarded : forwarded.substring(0, comma)).trim();
    }
    return request.getRemoteAddr();
  }
}
