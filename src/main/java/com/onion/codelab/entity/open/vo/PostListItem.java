package com.onion.codelab.entity.open.vo;

import java.time.OffsetDateTime;

/** 文章列表项：公开列表接口的返回元素，仅包含列表展示所需字段。 */
public class PostListItem {

  private Long id;
  private String slug;
  private String title;
  private String summary;
  private String coverUrl;

  /** 发布时间（时间戳带时区），列表按该字段倒序。 */
  private OffsetDateTime publishedAt;

  private Integer readingMinutes;
  private Long viewCount;

  /** 足迹点地名，无足迹点时为 null。 */
  private String locationName;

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

  public String getCoverUrl() {
    return coverUrl;
  }

  public void setCoverUrl(String coverUrl) {
    this.coverUrl = coverUrl;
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

  public String getLocationName() {
    return locationName;
  }

  public void setLocationName(String locationName) {
    this.locationName = locationName;
  }
}
