package com.gis.console.controller.auth;

import com.gis.console.common.ApiResponse;
import com.gis.console.common.BizException;
import com.gis.console.common.ClientIpResolver;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.dto.LoginChallengeRequest;
import com.gis.console.entity.auth.dto.LoginRequest;
import com.gis.console.entity.auth.vo.LoginChallengeResponse;
import com.gis.console.entity.auth.vo.LoginResponse;
import com.gis.console.entity.auth.vo.MeResponse;
import com.gis.console.service.auth.AuthService;
import com.gis.console.service.auth.LoginChallengeService;
import com.gis.console.service.auth.LoginProtectionService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 鉴权接口：安全挑战签发、登录签发令牌与当前用户查询。 */
@Tag(name = "认证与登录", description = "获取登录安全挑战、账号登录与当前用户信息")
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

  private final AuthService authService;
  private final LoginChallengeService loginChallengeService;
  private final LoginProtectionService loginProtectionService;
  private final ClientIpResolver clientIpResolver;

  public AuthController(
      AuthService authService,
      LoginChallengeService loginChallengeService,
      LoginProtectionService loginProtectionService,
      ClientIpResolver clientIpResolver) {
    this.authService = authService;
    this.loginChallengeService = loginChallengeService;
    this.loginProtectionService = loginProtectionService;
    this.clientIpResolver = clientIpResolver;
  }

  /** 获取动态登录安全挑战（匿名可访问，按 IP 限流）。 */
  @Operation(summary = "获取登录安全挑战")
  @PostMapping("/challenge")
  public ApiResponse<LoginChallengeResponse> challenge(
      @Valid @RequestBody(required = false) LoginChallengeRequest request,
      HttpServletRequest servletRequest) {
    String clientIp = clientIpResolver.resolveClientIp(servletRequest);
    if (!loginProtectionService.allowChallengeRequest(clientIp)) {
      throw new BizException(ErrorCode.TOO_MANY_REQUESTS, "操作过于频繁，请稍后再试");
    }
    String username = request == null ? null : request.username();
    int failureLevel = loginProtectionService.currentFailureLevel(clientIp, username);
    return ApiResponse.ok(loginChallengeService.generate(clientIp, failureLevel));
  }

  @Operation(summary = "账号登录获取令牌")
  @PostMapping("/login")
  public ApiResponse<LoginResponse> login(
      @Valid @RequestBody LoginRequest request, HttpServletRequest servletRequest) {
    return ApiResponse.ok(
        authService.login(
            request.username(),
            request.password(),
            request.challengeId(),
            request.nonce(),
            clientIpResolver.resolveClientIp(servletRequest)));
  }

  @Operation(summary = "获取当前登录用户信息")
  @GetMapping("/me")
  public ApiResponse<MeResponse> me(Authentication authentication) {
    return ApiResponse.ok(authService.me(authentication.getName()));
  }
}
