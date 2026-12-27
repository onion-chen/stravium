package com.gis.console.entity.auth.vo;

/** 登录安全挑战响应（SHA-256 工作量证明参数）。 */
public record LoginChallengeResponse(
    String challengeId, String salt, String algorithm, int difficulty, long expiresIn) {}
