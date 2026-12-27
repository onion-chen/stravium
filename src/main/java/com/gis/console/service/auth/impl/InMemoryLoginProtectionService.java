package com.gis.console.service.auth.impl;

import com.gis.console.service.auth.LoginProtectionService;
import java.time.Duration;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 内存版登录防爆破保护（{@code app.rate-limit.store=memory}）：单机兜底，含容量上限与闲置淘汰。 */
@Component
@ConditionalOnProperty(name = "app.rate-limit.store", havingValue = "memory", matchIfMissing = true)
public class InMemoryLoginProtectionService implements LoginProtectionService {

  static final int CHALLENGE_LIMIT = 20;
  static final int IP_FAILURE_LIMIT = 5;
  static final long IP_WINDOW_SECONDS = 60L;
  static final long ACCOUNT_WINDOW_SECONDS = 7200L;
  private static final int DEFAULT_MAX_ENTRIES = 10_000;
  private static final Duration DEFAULT_IDLE_TTL = Duration.ofHours(2);
  static final String OVERFLOW_KEY = "__overflow__";

  private final Map<String, CounterEntry> challengeCounters = new ConcurrentHashMap<>();
  private final Map<String, CounterEntry> ipFailureCounters = new ConcurrentHashMap<>();
  private final Map<String, AccountEntry> accountEntries = new ConcurrentHashMap<>();
  private final int maxEntries;
  private final long idleTtlNanos;
  private final LongSupplier clock;

  public InMemoryLoginProtectionService() {
    this(DEFAULT_MAX_ENTRIES, DEFAULT_IDLE_TTL, System::nanoTime);
  }

  InMemoryLoginProtectionService(int maxEntries, Duration idleTtl, LongSupplier clock) {
    this.maxEntries = maxEntries;
    this.idleTtlNanos = idleTtl.toNanos();
    this.clock = clock;
  }

  @Override
  public boolean allowChallengeRequest(String clientIp) {
    long now = clock.getAsLong();
    String key = keyForMap(challengeCounters, normalizeIp(clientIp), now);
    CounterEntry entry = challengeCounters.computeIfAbsent(key, ignored -> new CounterEntry(now));
    synchronized (entry) {
      if ((now - entry.windowStartNanos) >= Duration.ofSeconds(IP_WINDOW_SECONDS).toNanos()) {
        entry.windowStartNanos = now;
        entry.count = 0;
      }
      entry.lastAccessNanos = now;
      if (entry.count >= CHALLENGE_LIMIT) {
        return false;
      }
      entry.count++;
      return true;
    }
  }

  @Override
  public long checkLoginBlockedSeconds(String clientIp, String username) {
    long now = clock.getAsLong();
    long ipWait = remainingIpWaitSeconds(normalizeIp(clientIp), now);
    long accountWait = remainingAccountLockSeconds(normalizeUsername(username), now);
    return Math.max(ipWait, accountWait);
  }

  @Override
  public int currentFailureLevel(String clientIp, String username) {
    long now = clock.getAsLong();
    int ipCount = currentIpFailureCount(normalizeIp(clientIp), now);
    int accountCount = currentAccountFailureCount(normalizeUsername(username), now);
    return Math.max(ipCount, accountCount);
  }

  @Override
  public void recordChallengeFailure(String clientIp) {
    long now = clock.getAsLong();
    incrementIpFailure(normalizeIp(clientIp), now);
  }

  @Override
  public long recordPasswordFailure(String clientIp, String username) {
    long now = clock.getAsLong();
    incrementIpFailure(normalizeIp(clientIp), now);
    String normUser = normalizeUsername(username);
    if (normUser == null) {
      return 0L;
    }
    String key = keyForMap(accountEntries, normUser, now);
    AccountEntry entry = accountEntries.computeIfAbsent(key, ignored -> new AccountEntry(now));
    synchronized (entry) {
      if ((now - entry.windowStartNanos) >= Duration.ofSeconds(ACCOUNT_WINDOW_SECONDS).toNanos()) {
        entry.windowStartNanos = now;
        entry.failures = 0;
        entry.lockedUntilNanos = 0L;
      }
      entry.lastAccessNanos = now;
      entry.failures++;
      long lockSeconds = lockSecondsForFailures(entry.failures);
      if (lockSeconds > 0) {
        long targetUntil = now + Duration.ofSeconds(lockSeconds).toNanos();
        if (entry.lockedUntilNanos == 0L || (targetUntil - entry.lockedUntilNanos) > 0) {
          entry.lockedUntilNanos = targetUntil;
        }
      }
      return lockSeconds;
    }
  }

  @Override
  public void recordLoginSuccess(String clientIp, String username) {
    ipFailureCounters.remove(normalizeIp(clientIp));
    String normUser = normalizeUsername(username);
    if (normUser != null) {
      accountEntries.remove(normUser);
    }
  }

  int trackedSize() {
    return ipFailureCounters.size();
  }

  static long lockSecondsForFailures(int failures) {
    if (failures >= 15) {
      return 7200L;
    }
    if (failures >= 10) {
      return 1800L;
    }
    if (failures >= 8) {
      return 300L;
    }
    if (failures >= 5) {
      return 60L;
    }
    return 0L;
  }

  private void incrementIpFailure(String ip, long now) {
    String key = keyForMap(ipFailureCounters, ip, now);
    CounterEntry entry = ipFailureCounters.computeIfAbsent(key, ignored -> new CounterEntry(now));
    synchronized (entry) {
      if ((now - entry.windowStartNanos) >= Duration.ofSeconds(IP_WINDOW_SECONDS).toNanos()) {
        entry.windowStartNanos = now;
        entry.count = 0;
      }
      entry.lastAccessNanos = now;
      entry.count++;
    }
  }

  private long remainingIpWaitSeconds(String ip, long now) {
    CounterEntry entry = ipFailureCounters.get(ip);
    if (entry == null) {
      return 0L;
    }
    synchronized (entry) {
      long elapsed = now - entry.windowStartNanos;
      long windowNanos = Duration.ofSeconds(IP_WINDOW_SECONDS).toNanos();
      if (elapsed >= windowNanos) {
        entry.count = 0;
        return 0L;
      }
      if (entry.count < IP_FAILURE_LIMIT) {
        return 0L;
      }
      return toCeilSeconds(windowNanos - elapsed);
    }
  }

  private long remainingAccountLockSeconds(String normUser, long now) {
    if (normUser == null) {
      return 0L;
    }
    AccountEntry entry = accountEntries.get(normUser);
    if (entry == null) {
      return 0L;
    }
    synchronized (entry) {
      if (entry.lockedUntilNanos == 0L) {
        return 0L;
      }
      long remaining = entry.lockedUntilNanos - now;
      if (remaining <= 0L) {
        entry.lockedUntilNanos = 0L;
        return 0L;
      }
      return toCeilSeconds(remaining);
    }
  }

  private int currentIpFailureCount(String ip, long now) {
    CounterEntry entry = ipFailureCounters.get(ip);
    if (entry == null) {
      return 0;
    }
    synchronized (entry) {
      if ((now - entry.windowStartNanos) >= Duration.ofSeconds(IP_WINDOW_SECONDS).toNanos()) {
        return 0;
      }
      return entry.count;
    }
  }

  private int currentAccountFailureCount(String normUser, long now) {
    if (normUser == null) {
      return 0;
    }
    AccountEntry entry = accountEntries.get(normUser);
    if (entry == null) {
      return 0;
    }
    synchronized (entry) {
      if ((now - entry.windowStartNanos) >= Duration.ofSeconds(ACCOUNT_WINDOW_SECONDS).toNanos()) {
        return 0;
      }
      return entry.failures;
    }
  }

  private <T extends TimedEntry> String keyForMap(Map<String, T> map, String rawKey, long now) {
    if (!map.containsKey(rawKey) && map.size() >= maxEntries) {
      map.entrySet()
          .removeIf(item ->
              !OVERFLOW_KEY.equals(item.getKey())
                  && (now - item.getValue().lastAccessNanos) > idleTtlNanos);
      if (!map.containsKey(rawKey) && map.size() >= maxEntries) {
        return OVERFLOW_KEY;
      }
    }
    return rawKey;
  }

  private static long toCeilSeconds(long nanos) {
    if (nanos <= 0L) {
      return 0L;
    }
    return Math.max(1L, (nanos + 999_999_999L) / 1_000_000_000L);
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

  private abstract static class TimedEntry {
    volatile long windowStartNanos;
    volatile long lastAccessNanos;

    TimedEntry(long now) {
      this.windowStartNanos = now;
      this.lastAccessNanos = now;
    }
  }

  private static final class CounterEntry extends TimedEntry {
    int count;

    CounterEntry(long now) {
      super(now);
    }
  }

  private static final class AccountEntry extends TimedEntry {
    int failures;
    long lockedUntilNanos;

    AccountEntry(long now) {
      super(now);
    }
  }
}
