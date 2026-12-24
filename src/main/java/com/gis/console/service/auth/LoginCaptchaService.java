package com.gis.console.service.auth;

import com.gis.console.entity.auth.vo.CaptchaResponse;

/** 登录图形验证码服务接口。 */
public interface LoginCaptchaService {

  /** 生成新的登录图形验证码并写入存储。 */
  CaptchaResponse generate();

  /**
   * 校验并一次性消费验证码；未命中、已过期或文本不匹配均抛出业务校验异常（{@code 40001}）。
   *
   * @param captchaId 验证码标识
   * @param captchaCode 用户输入验证码
   */
  void verifyAndConsume(String captchaId, String captchaCode);
}
