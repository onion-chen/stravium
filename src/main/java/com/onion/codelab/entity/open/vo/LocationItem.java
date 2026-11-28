package com.onion.codelab.entity.open.vo;

import java.time.OffsetDateTime;

/** 足迹点：地图上的一个已发布文章写作地点。 */
public class LocationItem {

  /** 所属文章 ID。 */
  private Long postId;

  private String slug;
  private String title;

  /** 地点名，例如“杭州·西湖”。 */
  private String placeName;

  private Double lng;
  private Double lat;

  /** 文章发布时间。 */
  private OffsetDateTime publishedAt;

  public Long getPostId() {
    return postId;
  }

  public void setPostId(Long postId) {
    this.postId = postId;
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

  public String getPlaceName() {
    return placeName;
  }

  public void setPlaceName(String placeName) {
    this.placeName = placeName;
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

  public OffsetDateTime getPublishedAt() {
    return publishedAt;
  }

  public void setPublishedAt(OffsetDateTime publishedAt) {
    this.publishedAt = publishedAt;
  }
}
