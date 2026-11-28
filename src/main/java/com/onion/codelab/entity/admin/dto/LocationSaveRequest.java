package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/** 足迹点写入入参：geom 由数据库触发器依据经纬度生成，接口不接收几何。 */
public class LocationSaveRequest {

  @NotBlank(message = "地点名不能为空")
  @Size(max = 120, message = "地点名长度不能超过 120")
  private String placeName;

  @NotNull(message = "经度不能为空")
  @DecimalMin(value = "-180", message = "经度不能小于 -180")
  @DecimalMax(value = "180", message = "经度不能大于 180")
  private Double lng;

  @NotNull(message = "纬度不能为空")
  @DecimalMin(value = "-90", message = "纬度不能小于 -90")
  @DecimalMax(value = "90", message = "纬度不能大于 90")
  private Double lat;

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
