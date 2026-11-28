package com.onion.codelab.entity.auth.dto;

import jakarta.validation.constraints.NotBlank;

/** 登录入参：用户名 + 明文口令，仅用于校验，不落库。 */
public class LoginRequest {

  @NotBlank(message = "用户名不能为空")
  private String username;

  @NotBlank(message = "口令不能为空")
  private String password;

  public String getUsername() {
    return username;
  }

  public void setUsername(String username) {
    this.username = username;
  }

  public String getPassword() {
    return password;
  }

  public void setPassword(String password) {
    this.password = password;
  }
}
