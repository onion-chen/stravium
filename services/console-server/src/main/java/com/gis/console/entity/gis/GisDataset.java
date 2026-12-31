package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.gis.console.mybatis.DoubleArrayTypeHandler;
import com.gis.console.mybatis.PgJsonbTypeHandler;
import java.time.OffsetDateTime;

/** GIS 统一资产数据集实体（gis_core.gis_datasets）：支持矢量、影像、地形与三维模型。 */
@TableName(value = "gis_core.gis_datasets", autoResultMap = true)
public class GisDataset {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private Long folderId;
  private Long sourceDatasetId;
  private String name;
  private String category;
  private String rawKey;
  private Long fileSizeBytes;
  private String artifactKey;
  private String tableName;
  private Integer srid;

  @TableField(typeHandler = DoubleArrayTypeHandler.class)
  private Double[] bbox;

  private Double centerLng;
  private Double centerLat;
  private Double centerAlt;

  @TableField(typeHandler = PgJsonbTypeHandler.class)
  private String metaJson;

  private String status;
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

  public Long getSourceDatasetId() {
    return sourceDatasetId;
  }

  public void setSourceDatasetId(Long sourceDatasetId) {
    this.sourceDatasetId = sourceDatasetId;
  }

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getCategory() {
    return category;
  }

  public void setCategory(String category) {
    this.category = category;
  }

  public String getRawKey() {
    return rawKey;
  }

  public void setRawKey(String rawKey) {
    this.rawKey = rawKey;
  }

  public Long getFileSizeBytes() {
    return fileSizeBytes;
  }

  public void setFileSizeBytes(Long fileSizeBytes) {
    this.fileSizeBytes = fileSizeBytes;
  }

  public String getArtifactKey() {
    return artifactKey;
  }

  public void setArtifactKey(String artifactKey) {
    this.artifactKey = artifactKey;
  }

  public String getTableName() {
    return tableName;
  }

  public void setTableName(String tableName) {
    this.tableName = tableName;
  }

  public Integer getSrid() {
    return srid;
  }

  public void setSrid(Integer srid) {
    this.srid = srid;
  }

  public Double[] getBbox() {
    return bbox;
  }

  public void setBbox(Double[] bbox) {
    this.bbox = bbox;
  }

  public Double getCenterLng() {
    return centerLng;
  }

  public void setCenterLng(Double centerLng) {
    this.centerLng = centerLng;
  }

  public Double getCenterLat() {
    return centerLat;
  }

  public void setCenterLat(Double centerLat) {
    this.centerLat = centerLat;
  }

  public Double getCenterAlt() {
    return centerAlt;
  }

  public void setCenterAlt(Double centerAlt) {
    this.centerAlt = centerAlt;
  }

  public String getMetaJson() {
    return metaJson;
  }

  public void setMetaJson(String metaJson) {
    this.metaJson = metaJson;
  }

  public String getStatus() {
    return status;
  }

  public void setStatus(String status) {
    this.status = status;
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
