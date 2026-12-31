package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginProtectionService;
import java.util.List;
import java.util.Locale;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

/** 分布式登录防爆破保护（{@code app.rate-limit.store=redis}）：基于 Redis + Lua。 */
@Component
@ConditionalOnProperty(name = "app.rate-limit.store", havingValue = "redis")
public class RedisLoginProtectionService implements LoginProtectionService {

  private static final int CHALLENGE_LIMIT = 20;
  private static final int IP_FAILURE_LIMIT = 5;
  private static final long IP_WINDOW_SECONDS = 60L;
  private static final long ACCOUNT_WINDOW_SECONDS = 7200L;

  static final String CHALLENGE_KEY_PREFIX = "gis:rate:challenge:";
  static final String IP_FAIL_KEY_PREFIX = "gis:rate:login:ip:";
  static final String ACCOUNT_FAIL_KEY_PREFIX = "gis:rate:login:user:fail:";
  static final String ACCOUNT_LOCK_KEY_PREFIX = "gis:rate:login:user:lock:";

  private static final DefaultRedisScript<Long> ALLOW_WINDOW_SCRIPT =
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

  private static final DefaultRedisScript<Long> INCREMENT_WINDOW_SCRIPT =
      new DefaultRedisScript<>(
          """
          local current = redis.call('INCR', KEYS[1])
          if current == 1 then
            redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
          end
          return current
          """,
          Long.class);

  private static final DefaultRedisScript<Long> RECORD_ACCOUNT_FAILURE_SCRIPT =
      new DefaultRedisScript<>(
          """
          local failures = redis.call('INCR', KEYS[1])
          if failures == 1 then
            redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
          end
          local lockSec = 0
          if failures >= 15 then
            lockSec = 7200
          elseif failures >= 10 then
            lockSec = 1800
          elseif failures >= 8 then
            lockSec = 300
          elseif failures >= 5 then
            lockSec = 60
          end
          if lockSec > 0 then
            local existingTtl = redis.call('TTL', KEYS[2])
            if existingTtl < lockSec then
              redis.call('SET', KEYS[2], '1', 'EX', lockSec)
            end
          end
          return lockSec
          """,
          Long.class);

  private final StringRedisTemplate redisTemplate;

  public RedisLoginProtectionService(StringRedisTemplate redisTemplate) {
    this.redisTemplate = redisTemplate;
  }

  @Override
  public boolean allowChallengeRequest(String clientIp) {
    Long allowed =
        redisTemplate.execute(
            ALLOW_WINDOW_SCRIPT,
            List.of(CHALLENGE_KEY_PREFIX + normalizeIp(clientIp)),
            String.valueOf(CHALLENGE_LIMIT),
            String.valueOf(IP_WINDOW_SECONDS));
    return Long.valueOf(1L).equals(allowed);
  }

  @Override
  public long checkLoginBlockedSeconds(String clientIp, String username) {
    String ipKey = IP_FAIL_KEY_PREFIX + normalizeIp(clientIp);
    long ipWait = 0L;
    int ipFailures = parseInt(redisTemplate.opsForValue().get(ipKey));
    if (ipFailures >= IP_FAILURE_LIMIT) {
      Long ttl = redisTemplate.getExpire(ipKey);
      ipWait = (ttl != null && ttl > 0L) ? ttl : IP_WINDOW_SECONDS;
    }

    long accountWait = 0L;
    String normUser = normalizeUsername(username);
    if (normUser != null) {
      Long lockTtl = redisTemplate.getExpire(ACCOUNT_LOCK_KEY_PREFIX + normUser);
      if (lockTtl != null && lockTtl > 0L) {
        accountWait = lockTtl;
      }
    }
    return Math.max(ipWait, accountWait);
  }

  @Override
  public int currentFailureLevel(String clientIp, String username) {
    int ipFailures =
        parseInt(redisTemplate.opsForValue().get(IP_FAIL_KEY_PREFIX + normalizeIp(clientIp)));
    int accountFailures = 0;
    String normUser = normalizeUsername(username);
    if (normUser != null) {
      accountFailures =
          parseInt(redisTemplate.opsForValue().get(ACCOUNT_FAIL_KEY_PREFIX + normUser));
    }
    return Math.max(ipFailures, accountFailures);
  }

  @Override
  public void recordChallengeFailure(String clientIp) {
    redisTemplate.execute(
        INCREMENT_WINDOW_SCRIPT,
        List.of(IP_FAIL_KEY_PREFIX + normalizeIp(clientIp)),
        String.valueOf(IP_WINDOW_SECONDS));
  }

  @Override
  public long recordPasswordFailure(String clientIp, String username) {
    recordChallengeFailure(clientIp);
    String normUser = normalizeUsername(username);
    if (normUser == null) {
      return 0L;
    }
    Long lockSec =
        redisTemplate.execute(
            RECORD_ACCOUNT_FAILURE_SCRIPT,
            List.of(ACCOUNT_FAIL_KEY_PREFIX + normUser, ACCOUNT_LOCK_KEY_PREFIX + normUser),
            String.valueOf(ACCOUNT_WINDOW_SECONDS));
    return lockSec == null ? 0L : Math.max(0L, lockSec);
  }

  @Override
  public void recordLoginSuccess(String clientIp, String username) {
    redisTemplate.delete(IP_FAIL_KEY_PREFIX + normalizeIp(clientIp));
    String normUser = normalizeUsername(username);
    if (normUser != null) {
      redisTemplate.delete(
          List.of(ACCOUNT_FAIL_KEY_PREFIX + normUser, ACCOUNT_LOCK_KEY_PREFIX + normUser));
    }
  }

  private static int parseInt(String value) {
    if (value == null || value.isBlank()) {
      return 0;
    }
    try {
      return Math.max(0, Integer.parseInt(value.trim()));
    } catch (NumberFormatException ignored) {
      return 0;
    }
  }

  private static String normalizeIp(String clientIp) {
    return (clientIp == null || clientIp.isBlank()) ? "unknown" : clientIp.trim();
  }

  private static String normalizeUsername(String username) {
    if (username == null || username.isBlank()) {
      return null;
    }
    return username.trim().toLowerCase(Locale.ROOT);
  }
}
