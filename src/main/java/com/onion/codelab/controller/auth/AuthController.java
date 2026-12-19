package com.onion.codelab.controller.auth;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.common.ClientIpResolver;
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
  private final ClientIpResolver clientIpResolver;

  public AuthController(AuthService authService, ClientIpResolver clientIpResolver) {
    this.authService = authService;
    this.clientIpResolver = clientIpResolver;
  }

  /** 登录：同 IP 连续失败 5 次/分钟返回 42901。 */
  @PostMapping("/login")
  public ApiResponse<LoginResponse> login(
      @Valid @RequestBody LoginRequest request, HttpServletRequest servletRequest) {
    return ApiResponse.ok(
        authService.login(
            request.getUsername(),
            request.getPassword(),
            clientIpResolver.resolveClientIp(servletRequest)));
  }

  /** 当前管理员：用户名取自令牌 subject，令牌无效时由安全链返回 40101。 */
  @GetMapping("/me")
  public ApiResponse<MeResponse> me(Authentication authentication) {
    return ApiResponse.ok(authService.me(authentication.getName()));
  }
}
