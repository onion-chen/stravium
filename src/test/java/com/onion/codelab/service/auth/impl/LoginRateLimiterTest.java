package com.onion.codelab.service.auth.impl;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;

class LoginRateLimiterTest {

  @Test
  void allowsFiveAttemptsThenBlocksUntilRefund() {
    InMemoryLoginRateLimiter limiter = new InMemoryLoginRateLimiter();
    String ip = "203.0.113.10";
    for (int i = 0; i < 5; i++) {
      assertThat(limiter.tryConsume(ip)).isTrue();
    }
    assertThat(limiter.tryConsume(ip)).isFalse();
    limiter.refund(ip);
    assertThat(limiter.tryConsume(ip)).isTrue();
  }

  @Test
  void overflowDoesNotResetExistingBuckets() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginRateLimiter limiter =
        new InMemoryLoginRateLimiter(2, Duration.ofMinutes(2), clock::get);

    // 耗尽 A
    for (int i = 0; i < 5; i++) {
      assertThat(limiter.tryConsume("198.51.100.1")).isTrue();
    }
    assertThat(limiter.tryConsume("198.51.100.1")).isFalse();

    // 填满容量：B 占用第 2 个槽位
    assertThat(limiter.tryConsume("198.51.100.2")).isTrue();
    // C 与 D 落入兜底桶
    assertThat(limiter.tryConsume("198.51.100.3")).isTrue();
    assertThat(limiter.tryConsume("198.51.100.4")).isTrue();

    // A 仍被限流，未被整体清空
    assertThat(limiter.tryConsume("198.51.100.1")).isFalse();
    // 总条目数不超过上限 + 1 个兜底桶
    assertThat(limiter.trackedSize()).isLessThanOrEqualTo(3);
  }

  @Test
  void idleBucketsAreEvictedAfterTtl() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginRateLimiter limiter =
        new InMemoryLoginRateLimiter(2, Duration.ofMinutes(2), clock::get);

    assertThat(limiter.tryConsume("198.51.100.1")).isTrue();
    assertThat(limiter.tryConsume("198.51.100.2")).isTrue();

    // 推进 3 分钟，旧桶闲置过期
    clock.addAndGet(Duration.ofMinutes(3).toNanos());

    // 新 IP 可淘汰闲置条目并获得独立桶，连续 5 次均通过
    for (int i = 0; i < 5; i++) {
      assertThat(limiter.tryConsume("198.51.100.9")).isTrue();
    }
    assertThat(limiter.trackedSize()).isEqualTo(1);
  }
}
