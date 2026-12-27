package com.gis.console.entity.auth.dto;

import jakarta.validation.constraints.Size;

/** 登录安全挑战请求（可选携带用户名用于评估动态挑战难度）。 */
public record LoginChallengeRequest(@Size(max = 64, message = "用户名长度不能超过 64") String username) {}
