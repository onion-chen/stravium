package com.gis.console.entity.auth.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

/** 登录安全挑战请求（可选携带用户名用于评估动态挑战难度）。 */
@Schema(description = "登录安全挑战请求")
public record LoginChallengeRequest(
    @Schema(description = "登录用户名，可选，用于评估安全校验强度") @Size(max = 64, message = "用户名长度不能超过 64")
        String username) {}
