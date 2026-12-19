package com.onion.codelab.entity.admin;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.onion.codelab.mybatis.DoubleArrayTypeHandler;
import java.time.OffsetDateTime;

/** GIS 数据集表（gis_datasets）持久化实体。 */
@TableName(value = "gis_datasets", autoResultMap = true)
public class GisDataset {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private String name;
  private String dataType;
  private String rawKey;
  private String cogKey;
  private String tableName;
  private Integer srid;

  @TableField(typeHandler = DoubleArrayTypeHandler.class)
  private Double[] bbox;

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

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getDataType() {
    return dataType;
  }

  public void setDataType(String dataType) {
    this.dataType = dataType;
  }

  public String getRawKey() {
    return rawKey;
  }

  public void setRawKey(String rawKey) {
    this.rawKey = rawKey;
  }

  public String getCogKey() {
    return cogKey;
  }

  public void setCogKey(String cogKey) {
    this.cogKey = cogKey;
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
