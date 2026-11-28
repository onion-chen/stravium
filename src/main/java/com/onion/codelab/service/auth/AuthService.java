package com.onion.codelab.service.auth;

import com.onion.codelab.entity.auth.vo.LoginResponse;
import com.onion.codelab.entity.auth.vo.MeResponse;

/** 鉴权业务接口：账号口令校验、令牌签发与当前管理员查询。 */
public interface AuthService {

  /**
   * 登录：先做 IP 限流，再用 BCrypt 校验口令，成功后签发 2 小时令牌。
   *
   * @param username 用户名
   * @param password 明文口令
   * @param clientIp 调用方 IP，用于失败限流
   * @return 登录响应（令牌与有效期）
   */
  LoginResponse login(String username, String password, String clientIp);

  /**
   * 查询当前令牌对应的管理员信息，用户已被删除时按未认证处理。
   *
   * @param username 当前令牌中的用户名
   * @return 当前管理员信息
   */
  MeResponse me(String username);
}
