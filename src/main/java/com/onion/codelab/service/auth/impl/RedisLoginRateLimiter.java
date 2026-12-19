package com.onion.codelab.service.auth.impl;

import com.onion.codelab.service.auth.LoginRateLimiter;
import java.util.List;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

/**
 * 分布式登录失败限流（{@code app.rate-limit.store=redis}）：基于 Redis + Lua 实现多副本共享计数。
 *
 * <p>同一 IP 60 秒窗口内最多允许 5 次失败尝试，登录成功后安全扣减计数。
 */
@Component
@ConditionalOnProperty(name = "app.rate-limit.store", havingValue = "redis")
public class RedisLoginRateLimiter implements LoginRateLimiter {

  private static final int CAPACITY = 5;
  private static final long WINDOW_SECONDS = 60L;
  private static final String KEY_PREFIX = "ocl:rate:login:";

  /** 原子扣减脚本：计数未超限则 INCR（首次设置 TTL）并返回 1，否则返回 0。 */
  private static final DefaultRedisScript<Long> CONSUME_SCRIPT =
      new DefaultRedisScript<>(
          """
          local current = tonumber(redis.call('GET', KEYS[1]) or '0')
          if current >= tonumber(ARGV[1]) then
            return 0
          end
          current = redis.call('INCR', KEYS[1])
          if current == 1 then
            redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
          end
          return 1
          """,
          Long.class);

  /** 安全退还脚本：仅当计数大于 0 时 DECR，避免变为负数。 */
  private static final DefaultRedisScript<Long> REFUND_SCRIPT =
      new DefaultRedisScript<>(
          """
          local current = tonumber(redis.call('GET', KEYS[1]) or '0')
          if current > 0 then
            return redis.call('DECR', KEYS[1])
          end
          return 0
          """,
          Long.class);

  private final StringRedisTemplate redisTemplate;

  public RedisLoginRateLimiter(StringRedisTemplate redisTemplate) {
    this.redisTemplate = redisTemplate;
  }

  @Override
  public boolean tryConsume(String clientIp) {
    Long result =
        redisTemplate.execute(
            CONSUME_SCRIPT,
            List.of(keyFor(clientIp)),
            String.valueOf(CAPACITY),
            String.valueOf(WINDOW_SECONDS));
    return Long.valueOf(1L).equals(result);
  }

  @Override
  public void refund(String clientIp) {
    redisTemplate.execute(REFUND_SCRIPT, List.of(keyFor(clientIp)));
  }

  private static String keyFor(String clientIp) {
    String normalized = (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp.trim();
    return KEY_PREFIX + normalized;
  }
}
