package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginChallengeStore;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 内存版登录安全挑战存储（{@code app.auth.challenge.store=memory}）。 */
@Component
@ConditionalOnProperty(name = "app.auth.challenge.store", havingValue = "memory")
public class InMemoryLoginChallengeStore implements LoginChallengeStore {

  private static final int DEFAULT_MAX_ENTRIES = 10_000;

  private final Map<String, Entry> entries = new ConcurrentHashMap<>();
  private final int maxEntries;
  private final LongSupplier clock;

  public InMemoryLoginChallengeStore() {
    this(DEFAULT_MAX_ENTRIES, System::nanoTime);
  }

  InMemoryLoginChallengeStore(int maxEntries, LongSupplier clock) {
    this.maxEntries = maxEntries;
    this.clock = clock;
  }

  @Override
  public void save(String challengeId, ChallengeRecord record, Duration ttl) {
    long now = clock.getAsLong();
    if (!entries.containsKey(challengeId) && entries.size() >= maxEntries) {
      entries.entrySet().removeIf(item -> (now - item.getValue().expiresAtNanos) >= 0);
      if (!entries.containsKey(challengeId) && entries.size() >= maxEntries) {
        evictOldest();
      }
    }
    entries.put(challengeId, new Entry(record, now + ttl.toNanos(), now));
  }

  @Override
  public ChallengeRecord consume(String challengeId) {
    if (challengeId == null || challengeId.isBlank()) {
      return null;
    }
    Entry entry = entries.remove(challengeId);
    if (entry == null || (clock.getAsLong() - entry.expiresAtNanos) >= 0) {
      return null;
    }
    return entry.record;
  }

  int size() {
    return entries.size();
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

  private record Entry(ChallengeRecord record, long expiresAtNanos, long createdAtNanos) {}
}
