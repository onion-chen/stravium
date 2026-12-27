package com.gis.console.entity.auth.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 登录请求。 */
@Schema(description = "账号登录请求")
public record LoginRequest(
    @Schema(description = "登录用户名")
        @NotBlank(message = "用户名不能为空")
        @Size(max = 64, message = "用户名长度不能超过 64")
        String username,
    @Schema(description = "登录密码")
        @NotBlank(message = "口令不能为空")
        @Size(max = 128, message = "口令长度不能超过 128")
        String password,
    @Schema(description = "安全挑战标识，由获取挑战接口返回")
        @NotBlank(message = "安全校验标识不能为空")
        @Size(max = 64, message = "安全校验标识长度不能超过 64")
        String challengeId,
    @Schema(description = "安全挑战计算凭证")
        @NotBlank(message = "安全校验凭证不能为空")
        @Size(max = 32, message = "安全校验凭证长度不能超过 32")
        String nonce) {}
