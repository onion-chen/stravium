package com.gis.console.service.auth.impl;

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

    for (int i = 0; i < 5; i++) {
      assertThat(limiter.tryConsume("198.51.100.1")).isTrue();
    }
    assertThat(limiter.tryConsume("198.51.100.1")).isFalse();

    assertThat(limiter.tryConsume("198.51.100.2")).isTrue();
    assertThat(limiter.tryConsume("198.51.100.3")).isTrue();
    assertThat(limiter.tryConsume("198.51.100.4")).isTrue();

    assertThat(limiter.tryConsume("198.51.100.1")).isFalse();
    assertThat(limiter.trackedSize()).isLessThanOrEqualTo(3);
  }

  @Test
  void idleBucketsAreEvictedAfterTtl() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginRateLimiter limiter =
        new InMemoryLoginRateLimiter(2, Duration.ofMinutes(2), clock::get);

    assertThat(limiter.tryConsume("198.51.100.1")).isTrue();
    assertThat(limiter.tryConsume("198.51.100.2")).isTrue();

    clock.addAndGet(Duration.ofMinutes(3).toNanos());

    for (int i = 0; i < 5; i++) {
      assertThat(limiter.tryConsume("198.51.100.9")).isTrue();
    }
    assertThat(limiter.trackedSize()).isEqualTo(1);
  }
}
