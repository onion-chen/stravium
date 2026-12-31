package com.gis.console.service.auth.impl;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;

/** 内存版登录防爆破保护单元测试：挑战限流、IP 限流、账号指数退避锁定、成功清零与容量淘汰。 */
class LoginProtectionServiceTest {

  @Test
  void challengeEndpointRateLimitsAfterTwentyRequestsPerMinute() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginProtectionService service =
        new InMemoryLoginProtectionService(100, Duration.ofHours(2), clock::get);

    for (int i = 0; i < 20; i++) {
      assertThat(service.allowChallengeRequest("192.0.2.1")).isTrue();
    }
    assertThat(service.allowChallengeRequest("192.0.2.1")).isFalse();

    clock.addAndGet(Duration.ofSeconds(61).toNanos());
    assertThat(service.allowChallengeRequest("192.0.2.1")).isTrue();
  }

  @Test
  void accountLockoutEscalatesAcrossDifferentIps() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginProtectionService service =
        new InMemoryLoginProtectionService(100, Duration.ofHours(2), clock::get);

    for (int i = 0; i < 4; i++) {
      assertThat(service.recordPasswordFailure("198.51.100." + i, "Admin")).isEqualTo(0L);
      assertThat(service.checkLoginBlockedSeconds("198.51.100.99", "admin")).isEqualTo(0L);
    }

    // 第 5 次触发 60 秒锁定
    assertThat(service.recordPasswordFailure("198.51.100.10", "admin")).isEqualTo(60L);
    assertThat(service.checkLoginBlockedSeconds("203.0.113.5", "ADMIN")).isEqualTo(60L);

    // 继续失败至第 8 次 -> 300 秒
    service.recordPasswordFailure("198.51.100.11", "admin");
    service.recordPasswordFailure("198.51.100.12", "admin");
    assertThat(service.recordPasswordFailure("198.51.100.13", "admin")).isEqualTo(300L);

    // 第 10 次 -> 1800 秒
    service.recordPasswordFailure("198.51.100.14", "admin");
    assertThat(service.recordPasswordFailure("198.51.100.15", "admin")).isEqualTo(1800L);

    // 第 15 次 -> 7200 秒
    for (int i = 0; i < 4; i++) {
      service.recordPasswordFailure("198.51.100.2" + i, "admin");
    }
    assertThat(service.recordPasswordFailure("198.51.100.30", "admin")).isEqualTo(7200L);
    assertThat(service.checkLoginBlockedSeconds("203.0.113.9", "admin")).isEqualTo(7200L);
  }

  @Test
  void loginSuccessResetsFailuresAndLock() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginProtectionService service =
        new InMemoryLoginProtectionService(100, Duration.ofHours(2), clock::get);

    for (int i = 0; i < 5; i++) {
      service.recordPasswordFailure("10.0.0.1", "alice");
    }
    assertThat(service.checkLoginBlockedSeconds("10.0.0.1", "alice")).isGreaterThan(0L);

    service.recordLoginSuccess("10.0.0.1", "alice");
    assertThat(service.checkLoginBlockedSeconds("10.0.0.1", "alice")).isEqualTo(0L);
    assertThat(service.currentFailureLevel("10.0.0.1", "alice")).isEqualTo(0);
  }

  @Test
  void idleEntriesAreEvictedAndActiveOverflowSharesBucket() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginProtectionService service =
        new InMemoryLoginProtectionService(2, Duration.ofMinutes(2), clock::get);

    service.recordChallengeFailure("10.0.0.1");
    service.recordChallengeFailure("10.0.0.2");
    assertThat(service.trackedSize()).isEqualTo(2);

    // 活跃未闲置，第 3 个 IP 进入兜底桶
    service.recordChallengeFailure("10.0.0.3");
    assertThat(service.trackedSize()).isEqualTo(3);

    // 闲置超过 2 分钟后淘汰旧项
    clock.addAndGet(Duration.ofMinutes(3).toNanos());
    service.recordChallengeFailure("10.0.0.4");
    assertThat(service.trackedSize()).isLessThanOrEqualTo(2);
  }
}
