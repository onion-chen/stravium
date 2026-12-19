package com.onion.codelab.service.auth.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.auth.User;
import com.onion.codelab.entity.auth.vo.LoginResponse;
import com.onion.codelab.entity.auth.vo.MeResponse;
import com.onion.codelab.mapper.auth.UserMapper;
import com.onion.codelab.security.JwtService;
import com.onion.codelab.service.auth.AuthService;
import com.onion.codelab.service.auth.LoginRateLimiter;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 鉴权业务：账号口令校验、令牌签发与当前管理员查询。 */
@Service
public class AuthServiceImpl implements AuthService {

  private final UserMapper userMapper;
  private final PasswordEncoder passwordEncoder;
  private final JwtService jwtService;
  private final LoginRateLimiter loginRateLimiter;

  public AuthServiceImpl(
      UserMapper userMapper,
      PasswordEncoder passwordEncoder,
      JwtService jwtService,
      LoginRateLimiter loginRateLimiter) {
    this.userMapper = userMapper;
    this.passwordEncoder = passwordEncoder;
    this.jwtService = jwtService;
    this.loginRateLimiter = loginRateLimiter;
  }

  /**
   * 登录：先做 IP 限流，再用 BCrypt 校验口令，成功后签发 2 小时令牌。
   *
   * @param clientIp 调用方 IP，用于失败限流
   */
  @Override
  @Transactional(readOnly = true)
  public LoginResponse login(String username, String password, String clientIp) {
    // 配额在身份校验之前消耗：连续失败 5 次后直接拒绝，避免暴力猜解
    if (!loginRateLimiter.tryConsume(clientIp)) {
      throw new BizException(ErrorCode.TOO_MANY_REQUESTS, "登录失败次数过多，请稍后再试");
    }
    User user = findByUsername(username);
    // 统一使用同一提示，避免泄露用户名是否存在
    if (user == null || !passwordEncoder.matches(password, user.getPasswordHash())) {
      throw new BizException(ErrorCode.UNAUTHORIZED, "用户名或口令错误");
    }
    loginRateLimiter.refund(clientIp);
    return new LoginResponse(
        jwtService.issueToken(user.getUsername()), jwtService.expiresInSeconds());
  }

  /** 查询当前令牌对应的管理员信息，用户已被删除时按未认证处理。 */
  @Override
  @Transactional(readOnly = true)
  public MeResponse me(String username) {
    User user = findByUsername(username);
    if (user == null) {
      throw new BizException(ErrorCode.UNAUTHORIZED, "账号不存在或已被删除");
    }
    return new MeResponse(user.getUsername());
  }

  /** 按用户名精确查询，用户名在库中唯一。 */
  private User findByUsername(String username) {
    return userMapper.selectOne(new LambdaQueryWrapper<User>().eq(User::getUsername, username));
  }
}
