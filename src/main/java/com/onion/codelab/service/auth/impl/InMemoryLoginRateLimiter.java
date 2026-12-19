package com.onion.codelab.service.auth.impl;

import com.onion.codelab.service.auth.LoginRateLimiter;
import io.github.bucket4j.Bandwidth;
import io.github.bucket4j.Bucket;
import io.github.bucket4j.Refill;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/**
 * 内存版登录失败限流（{@code app.rate-limit.store=memory}）：同一 IP 每分钟仅允许 5 次失败尝试。
 *
 * <p>登录成功后会把令牌“退还”，因此正常登录不会被限流，只有连续失败才会触发 429。 桶按闲置时间过期淘汰（默认 2 分钟，此时桶早已回满，淘汰不会丢失状态）；达到容量上限且无法淘汰时， 新
 * IP 统一落到兜底桶，不会整体清空重置已有桶，避免伪造 IP 绕过限流或撑爆内存。
 */
@Component
@ConditionalOnProperty(name = "app.rate-limit.store", havingValue = "memory", matchIfMissing = true)
public class InMemoryLoginRateLimiter implements LoginRateLimiter {

  /** 每分钟允许的失败次数。 */
  private static final int CAPACITY = 5;

  /** 默认单 IP 桶数量上限。 */
  private static final int DEFAULT_MAX_ENTRIES = 10_000;

  /** 默认闲置过期时长：超过该时间未访问的桶可安全淘汰。 */
  private static final Duration DEFAULT_IDLE_TTL = Duration.ofMinutes(2);

  /** 容量耗尽且无法淘汰时，新 IP 共享的兜底桶键。 */
  static final String OVERFLOW_KEY = "__overflow__";

  private final Map<String, Entry> buckets = new ConcurrentHashMap<>();
  private final int maxEntries;
  private final long idleTtlNanos;
  private final LongSupplier clock;

  public InMemoryLoginRateLimiter() {
    this(DEFAULT_MAX_ENTRIES, DEFAULT_IDLE_TTL, System::nanoTime);
  }

  /** 包级可见构造器：供单元测试注入容量上限、过期时长与可控时钟。 */
  InMemoryLoginRateLimiter(int maxEntries, Duration idleTtl, LongSupplier clock) {
    this.maxEntries = maxEntries;
    this.idleTtlNanos = idleTtl.toNanos();
    this.clock = clock;
  }

  @Override
  public boolean tryConsume(String clientIp) {
    return entryFor(clientIp).bucket.tryConsume(1);
  }

  @Override
  public void refund(String clientIp) {
    entryFor(clientIp).bucket.addTokens(1);
  }

  /** 返回当前跟踪的桶数量（含可能的兜底桶），供单元测试断言。 */
  int trackedSize() {
    return buckets.size();
  }

  /** 取或建该 IP 的令牌桶条目：容量 5，每分钟匀速回填 5 个令牌。 */
  private Entry entryFor(String clientIp) {
    String key = (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp;
    long now = clock.getAsLong();
    if (!buckets.containsKey(key) && buckets.size() >= maxEntries) {
      evictIdle(now);
      // 仍然满时新 IP 共享兜底桶，绝不清空已有桶，防止重置他人限流状态
      if (!buckets.containsKey(key) && buckets.size() >= maxEntries) {
        key = OVERFLOW_KEY;
      }
    }
    Entry entry = buckets.computeIfAbsent(key, ignored -> new Entry(createBucket(), now));
    entry.lastAccessNanos = now;
    return entry;
  }

  /** 淘汰超过闲置阈值的普通桶（保留兜底桶）。 */
  private void evictIdle(long now) {
    buckets
        .entrySet()
        .removeIf(item ->
            !OVERFLOW_KEY.equals(item.getKey())
                && (now - item.getValue().lastAccessNanos) > idleTtlNanos);
  }

  private static Bucket createBucket() {
    return Bucket.builder()
        .addLimit(Bandwidth.classic(CAPACITY, Refill.greedy(CAPACITY, Duration.ofMinutes(1))))
        .build();
  }

  private static final class Entry {
    private final Bucket bucket;
    private volatile long lastAccessNanos;

    private Entry(Bucket bucket, long lastAccessNanos) {
      this.bucket = bucket;
      this.lastAccessNanos = lastAccessNanos;
    }
  }
}
