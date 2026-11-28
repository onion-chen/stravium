package com.onion.codelab.entity.admin.vo;

/** 足迹点视图：管理端写入后的回显。 */
public class LocationView {

  private Long postId;
  private String placeName;
  private Double lng;
  private Double lat;

  public Long getPostId() {
    return postId;
  }

  public void setPostId(Long postId) {
    this.postId = postId;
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
}
