package com.gis.console.service.auth;

import java.time.Duration;

/** 登录安全挑战存储抽象：支持 Redis 共享存储与内存兜底切换。 */
public interface LoginChallengeStore {

  /**
   * 挑战记录（绑定盐值、难度与申请方 IP）。
   *
   * @param salt 随机盐值（十六进制）
   * @param difficulty 要求 SHA-256 摘要前导零比特数
   * @param clientIp 申请挑战时的客户端 IP
   */
  record ChallengeRecord(String salt, int difficulty, String clientIp) {}

  /**
   * 保存挑战及有效期。
   *
   * @param challengeId 挑战标识
   * @param record 挑战参数
   * @param ttl 有效期
   */
  void save(String challengeId, ChallengeRecord record, Duration ttl);

  /**
   * 原子读取并删除挑战，确保一次性消费。
   *
   * @param challengeId 挑战标识
   * @return 命中的挑战参数；不存在或已过期时返回 {@code null}
   */
  ChallengeRecord consume(String challengeId);
}
