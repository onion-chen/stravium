package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;
import java.util.List;

/** 管理端文章详情：在列表项基础上补充正文、封面、创建时间与标签名。 */
public class PostAdminDetail extends PostAdminItem {

  private String contentMd;
  private String coverUrl;
  private OffsetDateTime createdAt;
  private List<String> tags;

  public String getContentMd() {
    return contentMd;
  }

  public void setContentMd(String contentMd) {
    this.contentMd = contentMd;
  }

  public String getCoverUrl() {
    return coverUrl;
  }

  public void setCoverUrl(String coverUrl) {
    this.coverUrl = coverUrl;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }

  public List<String> getTags() {
    return tags;
  }

  public void setTags(List<String> tags) {
    this.tags = tags;
  }
}
