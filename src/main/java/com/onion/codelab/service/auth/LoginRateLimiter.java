package com.onion.codelab.service.auth;

/**
 * 登录失败限流抽象：按客户端 IP 控制单位时间内的失败尝试次数。
 *
 * <p>单机模式使用内存令牌桶实现，集群模式通过 Redis 共享计数。
 */
public interface LoginRateLimiter {

  /** 尝试消耗一次配额，返回 false 表示该 IP 已被限流。 */
  boolean tryConsume(String clientIp);

  /** 登录成功后退还一次配额，保证正常登录不计入失败次数。 */
  void refund(String clientIp);
}
