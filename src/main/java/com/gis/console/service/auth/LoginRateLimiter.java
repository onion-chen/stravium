package com.gis.console.service.auth;

/** 登录失败限流抽象：按客户端 IP 控制单位时间内的失败次数。 */
public interface LoginRateLimiter {

  boolean tryConsume(String clientIp);

  void refund(String clientIp);
}
