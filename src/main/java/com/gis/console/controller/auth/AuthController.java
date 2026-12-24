package com.gis.console.controller.auth;

import com.gis.console.common.ApiResponse;
import com.gis.console.common.ClientIpResolver;
import com.gis.console.entity.auth.dto.LoginRequest;
import com.gis.console.entity.auth.vo.CaptchaResponse;
import com.gis.console.entity.auth.vo.LoginResponse;
import com.gis.console.entity.auth.vo.MeResponse;
import com.gis.console.service.auth.AuthService;
import com.gis.console.service.auth.LoginCaptchaService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 鉴权接口：验证码获取、登录签发令牌与当前用户查询。 */
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

  private final AuthService authService;
  private final LoginCaptchaService loginCaptchaService;
  private final ClientIpResolver clientIpResolver;

  public AuthController(
      AuthService authService,
      LoginCaptchaService loginCaptchaService,
      ClientIpResolver clientIpResolver) {
    this.authService = authService;
    this.loginCaptchaService = loginCaptchaService;
    this.clientIpResolver = clientIpResolver;
  }

  /** 获取登录图形验证码（匿名可访问）。 */
  @GetMapping("/captcha")
  public ApiResponse<CaptchaResponse> captcha() {
    return ApiResponse.ok(loginCaptchaService.generate());
  }

  @PostMapping("/login")
  public ApiResponse<LoginResponse> login(
      @Valid @RequestBody LoginRequest request, HttpServletRequest servletRequest) {
    return ApiResponse.ok(
        authService.login(
            request.username(),
            request.password(),
            request.captchaId(),
            request.captchaCode(),
            clientIpResolver.resolveClientIp(servletRequest)));
  }

  @GetMapping("/me")
  public ApiResponse<MeResponse> me(Authentication authentication) {
    return ApiResponse.ok(authService.me(authentication.getName()));
  }
}
