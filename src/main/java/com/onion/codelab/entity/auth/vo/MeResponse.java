package com.onion.codelab.entity.auth.vo;

/** 当前登录管理员信息，仅暴露用户名。 */
public class MeResponse {

  private String username;

  public MeResponse() {}

  public MeResponse(String username) {
    this.username = username;
  }

  public String getUsername() {
    return username;
  }

  public void setUsername(String username) {
    this.username = username;
  }
}
