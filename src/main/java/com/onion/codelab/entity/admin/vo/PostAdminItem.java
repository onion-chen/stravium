package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** 管理端文章列表项：含全部状态与后台关注的元信息。 */
public class PostAdminItem {

  private Long id;
  private String slug;
  private String title;
  private String summary;
  private String status;
  private OffsetDateTime publishedAt;
  private Integer readingMinutes;
  private Long viewCount;
  private OffsetDateTime updatedAt;

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public String getSlug() {
    return slug;
  }

  public void setSlug(String slug) {
    this.slug = slug;
  }

  public String getTitle() {
    return title;
  }

  public void setTitle(String title) {
    this.title = title;
  }

  public String getSummary() {
    return summary;
  }

  public void setSummary(String summary) {
    this.summary = summary;
  }

  public String getStatus() {
    return status;
  }

  public void setStatus(String status) {
    this.status = status;
  }

  public OffsetDateTime getPublishedAt() {
    return publishedAt;
  }

  public void setPublishedAt(OffsetDateTime publishedAt) {
    this.publishedAt = publishedAt;
  }

  public Integer getReadingMinutes() {
    return readingMinutes;
  }

  public void setReadingMinutes(Integer readingMinutes) {
    this.readingMinutes = readingMinutes;
  }

  public Long getViewCount() {
    return viewCount;
  }

  public void setViewCount(Long viewCount) {
    this.viewCount = viewCount;
  }

  public OffsetDateTime getUpdatedAt() {
    return updatedAt;
  }

  public void setUpdatedAt(OffsetDateTime updatedAt) {
    this.updatedAt = updatedAt;
  }
}
