package com.onion.codelab.entity.auth;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

@TableName("users")
/** 管理员实体：映射 users 表，口令仅以 BCrypt 哈希形式存储。 */
public class User {

  @TableId(type = IdType.AUTO)
  private Long id;

  /** 登录名：全局唯一。 */
  private String username;

  /** BCrypt 口令哈希，禁止明文落库。 */
  private String passwordHash;

  /** 创建时间：由数据库默认值填充，业务代码不写。 */
  private OffsetDateTime createdAt;

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public String getUsername() {
    return username;
  }

  public void setUsername(String username) {
    this.username = username;
  }

  public String getPasswordHash() {
    return passwordHash;
  }

  public void setPasswordHash(String passwordHash) {
    this.passwordHash = passwordHash;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }
}
