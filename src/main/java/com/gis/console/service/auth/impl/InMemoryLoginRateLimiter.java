package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginRateLimiter;
import io.github.bucket4j.Bandwidth;
import io.github.bucket4j.Bucket;
import io.github.bucket4j.Refill;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 内存版登录失败限流（{@code app.rate-limit.store=memory}）：闲置 2 分钟淘汰，容量满时新 IP 共享兜底桶。 */
@Component
@ConditionalOnProperty(name = "app.rate-limit.store", havingValue = "memory", matchIfMissing = true)
public class InMemoryLoginRateLimiter implements LoginRateLimiter {

  private static final int CAPACITY = 5;
  private static final int DEFAULT_MAX_ENTRIES = 10_000;
  private static final Duration DEFAULT_IDLE_TTL = Duration.ofMinutes(2);
  static final String OVERFLOW_KEY = "__overflow__";

  private final Map<String, Entry> buckets = new ConcurrentHashMap<>();
  private final int maxEntries;
  private final long idleTtlNanos;
  private final LongSupplier clock;

  public InMemoryLoginRateLimiter() {
    this(DEFAULT_MAX_ENTRIES, DEFAULT_IDLE_TTL, System::nanoTime);
  }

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

  int trackedSize() {
    return buckets.size();
  }

  private Entry entryFor(String clientIp) {
    String key = (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp;
    long now = clock.getAsLong();
    if (!buckets.containsKey(key) && buckets.size() >= maxEntries) {
      evictIdle(now);
      if (!buckets.containsKey(key) && buckets.size() >= maxEntries) {
        key = OVERFLOW_KEY;
      }
    }
    Entry entry = buckets.computeIfAbsent(key, ignored -> new Entry(createBucket(), now));
    entry.lastAccessNanos = now;
    return entry;
  }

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
