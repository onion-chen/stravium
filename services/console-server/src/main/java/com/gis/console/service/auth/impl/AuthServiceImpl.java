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
import com.gis.console.service.auth.LoginChallengeService;
import com.gis.console.service.auth.LoginProtectionService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 鉴权业务实现：账号+IP 双维限流与指数退避锁定 + 动态 PoW 挑战 + 恒定耗时 BCrypt 校验 + HS256 JWT 签发。 */
@Service
public class AuthServiceImpl implements AuthService {

  private static final Logger log = LoggerFactory.getLogger(AuthServiceImpl.class);

  /** 用户不存在时仍执行一次同强度 BCrypt 校验，消除耗时侧信道。 */
  private static final String DUMMY_PASSWORD_HASH =
      "$2a$10$7EqJtq98hPqEX7fNZaFWoOHi7mN0x2Q8tK9X8eC9vN5gZ6pH2nJ1y";

  private final UserMapper userMapper;
  private final PasswordEncoder passwordEncoder;
  private final JwtService jwtService;
  private final LoginProtectionService loginProtectionService;
  private final LoginChallengeService loginChallengeService;

  public AuthServiceImpl(
      UserMapper userMapper,
      PasswordEncoder passwordEncoder,
      JwtService jwtService,
      LoginProtectionService loginProtectionService,
      LoginChallengeService loginChallengeService) {
    this.userMapper = userMapper;
    this.passwordEncoder = passwordEncoder;
    this.jwtService = jwtService;
    this.loginProtectionService = loginProtectionService;
    this.loginChallengeService = loginChallengeService;
  }

  @Override
  @Transactional(readOnly = true)
  public LoginResponse login(
      String username, String password, String challengeId, String nonce, String clientIp) {
    long waitSeconds = loginProtectionService.checkLoginBlockedSeconds(clientIp, username);
    if (waitSeconds > 0L) {
      log.warn("登录被拦截（限流/锁定）: ip={}, username={}, waitSeconds={}", clientIp, username, waitSeconds);
      throw new BizException(ErrorCode.TOO_MANY_REQUESTS, formatLockMessage(waitSeconds));
    }

    try {
      loginChallengeService.verifyAndConsume(challengeId, nonce, clientIp);
    } catch (BizException ex) {
      loginProtectionService.recordChallengeFailure(clientIp);
      log.warn("登录安全校验失败: ip={}, username={}", clientIp, username);
      throw ex;
    }

    User user = findByUsername(username);
    String candidateHash = user != null ? user.getPasswordHash() : DUMMY_PASSWORD_HASH;
    boolean matched = passwordEncoder.matches(password, candidateHash);
    if (user == null || !matched) {
      long lockSeconds = loginProtectionService.recordPasswordFailure(clientIp, username);
      log.warn("登录口令校验失败: ip={}, username={}, lockSeconds={}", clientIp, username, lockSeconds);
      throw new BizException(ErrorCode.UNAUTHORIZED, "用户名或口令错误");
    }

    loginProtectionService.recordLoginSuccess(clientIp, username);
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

  private static String formatLockMessage(long waitSeconds) {
    if (waitSeconds >= 120L) {
      long minutes = (waitSeconds + 59L) / 60L;
      return "登录尝试过多，请 " + minutes + " 分钟后再试";
    }
    return "登录尝试过多，请 " + Math.max(1L, waitSeconds) + " 秒后再试";
  }
}
