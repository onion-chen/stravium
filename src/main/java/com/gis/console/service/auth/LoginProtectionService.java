package com.gis.console.service.auth;

/** 登录防爆破保护服务：挑战接口限流、IP 限流、账号指数退避锁定与动态难度评估。 */
public interface LoginProtectionService {

  /**
   * 校验当前 IP 是否允许申请登录安全挑战（20 次/分钟）。
   *
   * @param clientIp 客户端 IP
   * @return 允许返回 {@code true}
   */
  boolean allowChallengeRequest(String clientIp);

  /**
   * 检查当前 IP 或账号是否处于限流/锁定状态。
   *
   * @param clientIp 客户端 IP
   * @param username 登录用户名
   * @return 剩余等待秒数；未受限时返回 {@code 0}
   */
  long checkLoginBlockedSeconds(String clientIp, String username);

  /**
   * 获取当前失败级别（取 IP 最近失败次数与账号连续失败次数的最大值），用于动态调整挑战难度。
   *
   * @param clientIp 客户端 IP
   * @param username 登录用户名
   * @return 失败级别（非负整数）
   */
  int currentFailureLevel(String clientIp, String username);

  /**
   * 记录一次挑战校验失败（仅计入 IP 维度，防止恶意锁定他人账号）。
   *
   * @param clientIp 客户端 IP
   */
  void recordChallengeFailure(String clientIp);

  /**
   * 记录一次账号口令错误（同时计入 IP 与账号维度，并按阶梯触发账号锁定）。
   *
   * @param clientIp 客户端 IP
   * @param username 登录用户名
   * @return 本次触发的锁定秒数；未触发锁定时返回 {@code 0}
   */
  long recordPasswordFailure(String clientIp, String username);

  /**
   * 登录成功后清理账号连续失败与锁定状态，并释放 IP 失败计数。
   *
   * @param clientIp 客户端 IP
   * @param username 登录用户名
   */
  void recordLoginSuccess(String clientIp, String username);
}
