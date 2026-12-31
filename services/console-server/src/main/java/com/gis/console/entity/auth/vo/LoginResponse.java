package com.gis.console.entity.auth.vo;

/** 登录响应。 */
public record LoginResponse(String accessToken, long expiresIn) {}
