package com.onion.codelab.service.auth.impl;

import io.github.bucket4j.Bandwidth;
import io.github.bucket4j.Bucket;
import io.github.bucket4j.Refill;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.stereotype.Component;

/**
 * 登录失败限流：同一 IP 每分钟仅允许 5 次失败尝试，内存令牌桶实现。
 *
 * <p>登录成功后会把令牌“退还”，因此正常登录不会被限流，只有连续失败才会触发 429。 单实例部署使用内存桶即可；多实例需换成分布式桶（如 Redis），当前设计不涉及。
 */
@Component
public class LoginRateLimiter {

  /** 每分钟允许的失败次数。 */
  private static final int CAPACITY = 5;

  /** 单 IP 桶数量上限，超出后整体清空，避免被大量伪造 IP 撑爆内存。 */
  private static final int MAX_ENTRIES = 10_000;

  private final Map<String, Bucket> buckets = new ConcurrentHashMap<>();

  /** 尝试消耗一次配额，返回 false 表示该 IP 本轮失败次数已用尽。 */
  public boolean tryConsume(String clientIp) {
    if (buckets.size() > MAX_ENTRIES) {
      // 简单兜底：内存压力过大时重置全部桶，宁可短暂放宽也不拖垮进程
      buckets.clear();
    }
    return bucketFor(clientIp).tryConsume(1);
  }

  /** 登录成功后退还一次配额，保证成功登录不计入失败次数。 */
  public void refund(String clientIp) {
    bucketFor(clientIp).addTokens(1);
  }

  /** 取或建该 IP 的令牌桶：容量 5，每分钟匀速回填 5 个令牌。 */
  private Bucket bucketFor(String clientIp) {
    String key = (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp;
    return buckets.computeIfAbsent(
        key,
        ignored ->
            Bucket.builder()
                .addLimit(
                    Bandwidth.classic(CAPACITY, Refill.greedy(CAPACITY, Duration.ofMinutes(1))))
                .build());
  }
}
