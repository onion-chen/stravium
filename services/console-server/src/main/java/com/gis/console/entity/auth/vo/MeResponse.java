package com.gis.console.entity.auth.vo;

/** 当前登录用户信息。 */
public record MeResponse(Long id, String username, String role) {}
