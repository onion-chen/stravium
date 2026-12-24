package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginCaptchaStore;
import java.time.Duration;
import java.util.List;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

/** Redis 版登录验证码存储（{@code app.captcha.store=redis}，默认）：Lua 原子读取并删除。 */
@Component
@ConditionalOnProperty(name = "app.captcha.store", havingValue = "redis", matchIfMissing = true)
public class RedisLoginCaptchaStore implements LoginCaptchaStore {

  static final String KEY_PREFIX = "gis:captcha:login:";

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

  public RedisLoginCaptchaStore(StringRedisTemplate redisTemplate) {
    this.redisTemplate = redisTemplate;
  }

  @Override
  public void save(String captchaId, String code, Duration ttl) {
    redisTemplate.opsForValue().set(keyFor(captchaId), code, ttl);
  }

  @Override
  public String consume(String captchaId) {
    if (captchaId == null || captchaId.isBlank()) {
      return null;
    }
    return redisTemplate.execute(CONSUME_SCRIPT, List.of(keyFor(captchaId)));
  }

  private static String keyFor(String captchaId) {
    return KEY_PREFIX + captchaId;
  }
}
