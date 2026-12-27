package com.gis.console.service.auth.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.vo.LoginChallengeResponse;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;

/** 登录安全挑战服务单元测试：动态难度、PoW 校验、一次性消费、IP 绑定与过期淘汰。 */
class LoginChallengeServiceTest {

  @Test
  void generateReturnsDynamicDifficultyBasedOnFailureLevel() {
    InMemoryLoginChallengeStore store = new InMemoryLoginChallengeStore();
    LoginChallengeServiceImpl service =
        new LoginChallengeServiceImpl(store, Duration.ofMinutes(3), 14);

    LoginChallengeResponse level0 = service.generate("127.0.0.1", 0);
    LoginChallengeResponse level2 = service.generate("127.0.0.1", 2);
    LoginChallengeResponse level5 = service.generate("127.0.0.1", 5);
    LoginChallengeResponse level10 = service.generate("127.0.0.1", 10);

    assertThat(level0.challengeId()).hasSize(32).matches("^[0-9a-f]{32}$");
    assertThat(level0.salt()).hasSize(32).matches("^[0-9a-f]{32}$");
    assertThat(level0.algorithm()).isEqualTo("SHA-256");
    assertThat(level0.expiresIn()).isEqualTo(180);
    assertThat(level0.difficulty()).isEqualTo(14);
    assertThat(level2.difficulty()).isEqualTo(16);
    assertThat(level5.difficulty()).isEqualTo(18);
    assertThat(level10.difficulty()).isEqualTo(20);
  }

  @Test
  void validNoncePassesOnceAndRejectsReplay() {
    InMemoryLoginChallengeStore store = new InMemoryLoginChallengeStore();
    LoginChallengeServiceImpl service =
        new LoginChallengeServiceImpl(store, Duration.ofMinutes(3), 8);

    LoginChallengeResponse challenge = service.generate("10.0.0.1", 0);
    String nonce = solvePow(challenge.salt(), challenge.difficulty());

    service.verifyAndConsume(challenge.challengeId(), nonce, "10.0.0.1");

    assertThatThrownBy(() -> service.verifyAndConsume(challenge.challengeId(), nonce, "10.0.0.1"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void wrongNonceConsumesChallengeImmediately() {
    InMemoryLoginChallengeStore store = new InMemoryLoginChallengeStore();
    LoginChallengeServiceImpl service =
        new LoginChallengeServiceImpl(store, Duration.ofMinutes(3), 8);

    LoginChallengeResponse challenge = service.generate("10.0.0.1", 0);
    String validNonce = solvePow(challenge.salt(), challenge.difficulty());

    assertThatThrownBy(
            () -> service.verifyAndConsume(challenge.challengeId(), "bad-nonce", "10.0.0.1"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(
            () -> service.verifyAndConsume(challenge.challengeId(), validNonce, "10.0.0.1"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void mismatchedClientIpIsRejected() {
    InMemoryLoginChallengeStore store = new InMemoryLoginChallengeStore();
    LoginChallengeServiceImpl service =
        new LoginChallengeServiceImpl(store, Duration.ofMinutes(3), 8);

    LoginChallengeResponse challenge = service.generate("10.0.0.1", 0);
    String validNonce = solvePow(challenge.salt(), challenge.difficulty());

    assertThatThrownBy(
            () -> service.verifyAndConsume(challenge.challengeId(), validNonce, "10.0.0.2"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void expiredChallengeThrowsValidationError() {
    AtomicLong clock = new AtomicLong(0L);
    InMemoryLoginChallengeStore store = new InMemoryLoginChallengeStore(10, clock::get);
    LoginChallengeServiceImpl service =
        new LoginChallengeServiceImpl(store, Duration.ofSeconds(30), 8);

    LoginChallengeResponse challenge = service.generate("10.0.0.1", 0);
    String validNonce = solvePow(challenge.salt(), challenge.difficulty());

    clock.addAndGet(Duration.ofSeconds(31).toNanos());

    assertThatThrownBy(
            () -> service.verifyAndConsume(challenge.challengeId(), validNonce, "10.0.0.1"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  private static String solvePow(String salt, int difficulty) {
    try {
      MessageDigest md = MessageDigest.getInstance("SHA-256");
      for (long n = 0; n < 10_000_000L; n++) {
        String nonce = Long.toString(n);
        md.reset();
        byte[] digest = md.digest((salt + ":" + nonce).getBytes(StandardCharsets.UTF_8));
        if (LoginChallengeServiceImpl.hasLeadingZeroBits(digest, difficulty)) {
          return nonce;
        }
      }
      throw new IllegalStateException("未能求得有效 PoW nonce");
    } catch (Exception e) {
      throw new RuntimeException(e);
    }
  }
}
