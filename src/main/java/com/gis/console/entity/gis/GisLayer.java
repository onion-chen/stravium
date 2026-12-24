package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.gis.console.mybatis.PgJsonbTypeHandler;
import java.time.OffsetDateTime;

/** GIS 发布图层实体（gis_core.gis_layers）：覆盖 WMS/WMTS、WFS、Terrain 与 3D Tiles。 */
@TableName(value = "gis_core.gis_layers", autoResultMap = true)
public class GisLayer {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private Long folderId;
  private Long datasetId;
  private String slug;
  private String name;
  private String serviceType;
  private String serviceVersion;
  private String styleKey;

  @TableField(typeHandler = PgJsonbTypeHandler.class)
  private String styleJson;

  private Integer styleVersion;
  private String visibility;
  private Integer minZoom;
  private Integer maxZoom;
  private Boolean enabled;
  private OffsetDateTime createdAt;
  private OffsetDateTime updatedAt;

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public Long getTenantId() {
    return tenantId;
  }

  public void setTenantId(Long tenantId) {
    this.tenantId = tenantId;
  }

  public Long getFolderId() {
    return folderId;
  }

  public void setFolderId(Long folderId) {
    this.folderId = folderId;
  }

  public Long getDatasetId() {
    return datasetId;
  }

  public void setDatasetId(Long datasetId) {
    this.datasetId = datasetId;
  }

  public String getSlug() {
    return slug;
  }

  public void setSlug(String slug) {
    this.slug = slug;
  }

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getServiceType() {
    return serviceType;
  }

  public void setServiceType(String serviceType) {
    this.serviceType = serviceType;
  }

  public String getServiceVersion() {
    return serviceVersion;
  }

  public void setServiceVersion(String serviceVersion) {
    this.serviceVersion = serviceVersion;
  }

  public String getStyleKey() {
    return styleKey;
  }

  public void setStyleKey(String styleKey) {
    this.styleKey = styleKey;
  }

  public String getStyleJson() {
    return styleJson;
  }

  public void setStyleJson(String styleJson) {
    this.styleJson = styleJson;
  }

  public Integer getStyleVersion() {
    return styleVersion;
  }

  public void setStyleVersion(Integer styleVersion) {
    this.styleVersion = styleVersion;
  }

  public String getVisibility() {
    return visibility;
  }

  public void setVisibility(String visibility) {
    this.visibility = visibility;
  }

  public Integer getMinZoom() {
    return minZoom;
  }

  public void setMinZoom(Integer minZoom) {
    this.minZoom = minZoom;
  }

  public Integer getMaxZoom() {
    return maxZoom;
  }

  public void setMaxZoom(Integer maxZoom) {
    this.maxZoom = maxZoom;
  }

  public Boolean getEnabled() {
    return enabled;
  }

  public void setEnabled(Boolean enabled) {
    this.enabled = enabled;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }

  public OffsetDateTime getUpdatedAt() {
    return updatedAt;
  }

  public void setUpdatedAt(OffsetDateTime updatedAt) {
    this.updatedAt = updatedAt;
  }
}
