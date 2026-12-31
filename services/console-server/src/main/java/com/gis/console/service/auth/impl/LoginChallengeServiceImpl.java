package com.gis.console.service.auth.impl;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.auth.vo.LoginChallengeResponse;
import com.gis.console.service.auth.LoginChallengeService;
import com.gis.console.service.auth.LoginChallengeStore;
import com.gis.console.service.auth.LoginChallengeStore.ChallengeRecord;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.HexFormat;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** 动态 SHA-256 工作量证明挑战实现：绑定 IP、一次性消费、失败越多难度越高。 */
@Service
public class LoginChallengeServiceImpl implements LoginChallengeService {

  static final String ALGORITHM = "SHA-256";
  private static final Duration DEFAULT_TTL = Duration.ofMinutes(3);
  private static final int DEFAULT_BASE_DIFFICULTY = 14;
  private static final int MAX_DIFFICULTY = 22;
  private static final String INVALID_MESSAGE = "安全校验未通过或已过期，请重试";

  private final SecureRandom random = new SecureRandom();
  private final HexFormat hexFormat = HexFormat.of();
  private final LoginChallengeStore challengeStore;
  private final Duration ttl;
  private final int baseDifficulty;

  public LoginChallengeServiceImpl(
      LoginChallengeStore challengeStore,
      @Value("${app.auth.challenge.ttl:3m}") Duration ttl,
      @Value("${app.auth.challenge.base-difficulty:14}") int baseDifficulty) {
    this.challengeStore = challengeStore;
    this.ttl = (ttl == null || ttl.isZero() || ttl.isNegative()) ? DEFAULT_TTL : ttl;
    this.baseDifficulty =
        (baseDifficulty < 1 || baseDifficulty > MAX_DIFFICULTY)
            ? DEFAULT_BASE_DIFFICULTY
            : baseDifficulty;
  }

  @Override
  public LoginChallengeResponse generate(String clientIp, int failureLevel) {
    String challengeId = randomHex16();
    String salt = randomHex16();
    int difficulty = resolveDifficulty(failureLevel);
    String normalizedIp = normalizeIp(clientIp);
    challengeStore.save(challengeId, new ChallengeRecord(salt, difficulty, normalizedIp), ttl);
    return new LoginChallengeResponse(challengeId, salt, ALGORITHM, difficulty, ttl.toSeconds());
  }

  @Override
  public void verifyAndConsume(String challengeId, String nonce, String clientIp) {
    if (challengeId == null || challengeId.isBlank() || nonce == null || nonce.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
    ChallengeRecord record = challengeStore.consume(challengeId.trim());
    if (record == null) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
    if (!record.clientIp().equals(normalizeIp(clientIp))) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
    byte[] digest = sha256(record.salt() + ":" + nonce.trim());
    if (!hasLeadingZeroBits(digest, record.difficulty())) {
      throw new BizException(ErrorCode.VALIDATION, INVALID_MESSAGE);
    }
  }

  int resolveDifficulty(int failureLevel) {
    int delta;
    if (failureLevel <= 1) {
      delta = 0;
    } else if (failureLevel <= 3) {
      delta = 2;
    } else if (failureLevel <= 6) {
      delta = 4;
    } else {
      delta = 6;
    }
    return Math.min(MAX_DIFFICULTY, baseDifficulty + delta);
  }

  private String randomHex16() {
    byte[] bytes = new byte[16];
    random.nextBytes(bytes);
    return hexFormat.formatHex(bytes);
  }

  private static String normalizeIp(String clientIp) {
    return (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp.trim();
  }

  private static byte[] sha256(String input) {
    try {
      MessageDigest md = MessageDigest.getInstance(ALGORITHM);
      return md.digest(input.getBytes(StandardCharsets.UTF_8));
    } catch (NoSuchAlgorithmException e) {
      throw new IllegalStateException("当前运行环境不支持 SHA-256", e);
    }
  }

  /** 判断摘要前导零比特数是否至少为 {@code bits}。 */
  static boolean hasLeadingZeroBits(byte[] digest, int bits) {
    int fullBytes = bits / 8;
    int remainderBits = bits % 8;
    for (int i = 0; i < fullBytes; i++) {
      if (digest[i] != 0) {
        return false;
      }
    }
    if (remainderBits == 0) {
      return true;
    }
    int mask = (0xFF << (8 - remainderBits)) & 0xFF;
    return (digest[fullBytes] & mask) == 0;
  }
}
