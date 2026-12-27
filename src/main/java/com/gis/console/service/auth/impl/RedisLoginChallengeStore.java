package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginChallengeStore;
import java.time.Duration;
import java.util.List;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

/** Redis 版登录安全挑战存储（{@code app.auth.challenge.store=redis}，默认）：Lua 原子读取并删除。 */
@Component
@ConditionalOnProperty(
    name = "app.auth.challenge.store",
    havingValue = "redis",
    matchIfMissing = true)
public class RedisLoginChallengeStore implements LoginChallengeStore {

  static final String KEY_PREFIX = "gis:auth:challenge:";

  private static final DefaultRedisScript<String> CONSUME_SCRIPT =
      new DefaultRedisScript<>(
          """
          local val = redis.call('GET', KEYS[1])
          if val then
            redis.call('DEL', KEYS[1])
          end
          return val
          """,
          String.class);

  private final StringRedisTemplate redisTemplate;

  public RedisLoginChallengeStore(StringRedisTemplate redisTemplate) {
    this.redisTemplate = redisTemplate;
  }

  @Override
  public void save(String challengeId, ChallengeRecord record, Duration ttl) {
    String serialized = record.salt() + "|" + record.difficulty() + "|" + record.clientIp();
    redisTemplate.opsForValue().set(keyFor(challengeId), serialized, ttl);
  }

  @Override
  public ChallengeRecord consume(String challengeId) {
    if (challengeId == null || challengeId.isBlank()) {
      return null;
    }
    String raw = redisTemplate.execute(CONSUME_SCRIPT, List.of(keyFor(challengeId)));
    if (raw == null || raw.isBlank()) {
      return null;
    }
    String[] parts = raw.split("\\|", 3);
    if (parts.length != 3) {
      return null;
    }
    try {
      return new ChallengeRecord(parts[0], Integer.parseInt(parts[1]), parts[2]);
    } catch (NumberFormatException ignored) {
      return null;
    }
  }

  private static String keyFor(String challengeId) {
    return KEY_PREFIX + challengeId;
  }
}
