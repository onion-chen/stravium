package com.gis.console.service.auth;

import java.time.Duration;

/** 登录验证码存储抽象：支持 Redis 共享存储与内存兜底切换。 */
public interface LoginCaptchaStore {

  /**
   * 保存验证码及有效期。
   *
   * @param captchaId 验证码标识
   * @param code 验证码文本
   * @param ttl 有效期
   */
  void save(String captchaId, String code, Duration ttl);

  /**
   * 原子读取并删除验证码，确保一次性消费。
   *
   * @param captchaId 验证码标识
   * @return 命中的验证码文本；不存在或已过期时返回 {@code null}
   */
  String consume(String captchaId);
}
