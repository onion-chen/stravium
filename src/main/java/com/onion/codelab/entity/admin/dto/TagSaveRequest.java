package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 标签写入入参：名称与 slug 均全局唯一。 */
public class TagSaveRequest {

  @NotBlank(message = "标签名不能为空")
  @Size(max = 40, message = "标签名长度不能超过 40")
  private String name;

  @NotBlank(message = "标签 slug 不能为空")
  @Size(max = 60, message = "标签 slug 长度不能超过 60")
  private String slug;

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getSlug() {
    return slug;
  }

  public void setSlug(String slug) {
    this.slug = slug;
  }
}
