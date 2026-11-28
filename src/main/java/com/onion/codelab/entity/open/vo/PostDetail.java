package com.onion.codelab.entity.open.vo;

import java.time.OffsetDateTime;

/** 文章详情：在列表项字段基础上增加 Markdown 正文与足迹点经纬度。 */
public class PostDetail {

  private Long id;
  private String slug;
  private String title;
  private String summary;
  private String contentMd;
  private String coverUrl;

  /** 发布时间（时间戳带时区）。 */
  private OffsetDateTime publishedAt;

  private Integer readingMinutes;
  private Long viewCount;

  /** 足迹点地名，无足迹点时为 null。 */
  private String locationName;

  /** 足迹点经度，无足迹点时为 null。 */
  private Double lng;

  /** 足迹点纬度，无足迹点时为 null。 */
  private Double lat;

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

  public Double getLng() {
    return lng;
  }

  public void setLng(Double lng) {
    this.lng = lng;
  }

  public Double getLat() {
    return lat;
  }

  public void setLat(Double lat) {
    this.lat = lat;
  }
}
