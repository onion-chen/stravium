package com.gis.console.service.auth;

import com.gis.console.entity.auth.vo.LoginChallengeResponse;

/** 登录安全挑战服务：生成与一次性校验动态 SHA-256 PoW 挑战。 */
public interface LoginChallengeService {

  /**
   * 为指定客户端与风险级别生成新的安全挑战。
   *
   * @param clientIp 客户端 IP
   * @param failureLevel 当前失败级别
   * @return 挑战参数
   */
  LoginChallengeResponse generate(String clientIp, int failureLevel);

  /**
   * 原子消费并校验挑战凭证。
   *
   * @param challengeId 挑战标识
   * @param nonce 前端计算出的凭证
   * @param clientIp 当前请求客户端 IP
   */
  void verifyAndConsume(String challengeId, String nonce, String clientIp);
}
