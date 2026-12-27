package com.gis.console.entity.auth.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 登录请求。 */
public record LoginRequest(
    @NotBlank(message = "用户名不能为空") @Size(max = 64, message = "用户名长度不能超过 64") String username,
    @NotBlank(message = "口令不能为空") @Size(max = 128, message = "口令长度不能超过 128") String password,
    @NotBlank(message = "安全校验标识不能为空") @Size(max = 64, message = "安全校验标识长度不能超过 64")
        String challengeId,
    @NotBlank(message = "安全校验凭证不能为空") @Size(max = 32, message = "安全校验凭证长度不能超过 32") String nonce) {}
