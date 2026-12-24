package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginCaptchaStore;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 内存版登录验证码存储（{@code app.captcha.store=memory}）：容量上限 10000，满时优先淘汰过期项再淘汰最旧项。 */
@Component
@ConditionalOnProperty(name = "app.captcha.store", havingValue = "memory")
public class InMemoryLoginCaptchaStore implements LoginCaptchaStore {

  private static final int DEFAULT_MAX_ENTRIES = 10_000;

  private final Map<String, Entry> entries = new ConcurrentHashMap<>();
  private final int maxEntries;
  private final LongSupplier clock;

  public InMemoryLoginCaptchaStore() {
    this(DEFAULT_MAX_ENTRIES, System::nanoTime);
  }

  InMemoryLoginCaptchaStore(int maxEntries, LongSupplier clock) {
    this.maxEntries = maxEntries;
    this.clock = clock;
  }

  @Override
  public void save(String captchaId, String code, Duration ttl) {
    long now = clock.getAsLong();
    if (!entries.containsKey(captchaId) && entries.size() >= maxEntries) {
      evictExpired(now);
      if (!entries.containsKey(captchaId) && entries.size() >= maxEntries) {
        evictOldest();
      }
    }
    entries.put(captchaId, new Entry(code, now + ttl.toNanos(), now));
  }

  @Override
  public String consume(String captchaId) {
    if (captchaId == null || captchaId.isBlank()) {
      return null;
    }
    Entry entry = entries.remove(captchaId);
    if (entry == null || (clock.getAsLong() - entry.expiresAtNanos) >= 0) {
      return null;
    }
    return entry.code;
  }

  int size() {
    return entries.size();
  }

  private void evictExpired(long now) {
    entries.entrySet().removeIf(item -> (now - item.getValue().expiresAtNanos) >= 0);
  }

  private void evictOldest() {
    String oldestKey = null;
    long oldestCreatedAt = 0L;
    for (Map.Entry<String, Entry> item : entries.entrySet()) {
      long createdAt = item.getValue().createdAtNanos;
      if (oldestKey == null || (createdAt - oldestCreatedAt) < 0) {
        oldestKey = item.getKey();
        oldestCreatedAt = createdAt;
      }
    }
    if (oldestKey != null) {
      entries.remove(oldestKey);
    }
  }

  private record Entry(String code, long expiresAtNanos, long createdAtNanos) {}
}
