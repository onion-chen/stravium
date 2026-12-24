package com.gis.console.service.auth.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.User;
import com.gis.console.entity.auth.vo.LoginResponse;
import com.gis.console.entity.auth.vo.MeResponse;
import com.gis.console.mapper.auth.UserMapper;
import com.gis.console.security.JwtService;
import com.gis.console.service.auth.AuthService;
import com.gis.console.service.auth.LoginCaptchaService;
import com.gis.console.service.auth.LoginRateLimiter;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 鉴权业务实现：IP 限流 + 图形验证码 + BCrypt 校验 + HS256 JWT 签发。 */
@Service
public class AuthServiceImpl implements AuthService {

  private final UserMapper userMapper;
  private final PasswordEncoder passwordEncoder;
  private final JwtService jwtService;
  private final LoginRateLimiter loginRateLimiter;
  private final LoginCaptchaService loginCaptchaService;

  public AuthServiceImpl(
      UserMapper userMapper,
      PasswordEncoder passwordEncoder,
      JwtService jwtService,
      LoginRateLimiter loginRateLimiter,
      LoginCaptchaService loginCaptchaService) {
    this.userMapper = userMapper;
    this.passwordEncoder = passwordEncoder;
    this.jwtService = jwtService;
    this.loginRateLimiter = loginRateLimiter;
    this.loginCaptchaService = loginCaptchaService;
  }

  @Override
  @Transactional(readOnly = true)
  public LoginResponse login(
      String username, String password, String captchaId, String captchaCode, String clientIp) {
    if (!loginRateLimiter.tryConsume(clientIp)) {
      throw new BizException(ErrorCode.TOO_MANY_REQUESTS, "登录失败次数过多，请稍后再试");
    }
    loginCaptchaService.verifyAndConsume(captchaId, captchaCode);
    User user = findByUsername(username);
    if (user == null || !passwordEncoder.matches(password, user.getPasswordHash())) {
      throw new BizException(ErrorCode.UNAUTHORIZED, "用户名或口令错误");
    }
    loginRateLimiter.refund(clientIp);
    return new LoginResponse(jwtService.issueToken(user.getUsername()), jwtService.getTtlSeconds());
  }

  @Override
  @Transactional(readOnly = true)
  public MeResponse me(String username) {
    User user = findByUsername(username);
    if (user == null) {
      throw new BizException(ErrorCode.UNAUTHORIZED);
    }
    return new MeResponse(user.getId(), user.getUsername(), user.getRole());
  }

  private User findByUsername(String username) {
    if (username == null || username.isBlank()) {
      return null;
    }
    return userMapper.selectOne(
        new LambdaQueryWrapper<User>().eq(User::getUsername, username.trim()).last("LIMIT 1"));
  }
}
