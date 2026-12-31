package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.gis.console.mybatis.PgJsonbTypeHandler;
import java.time.OffsetDateTime;

/** 图层渲染样式模板持久化实体（对应 {@code gis_core.gis_style_templates}）。 */
@TableName(value = "gis_core.gis_style_templates", autoResultMap = true)
public class GisStyleTemplate {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private String name;
  private String description;
  private String category;
  private String geometryType;

  @TableField(typeHandler = PgJsonbTypeHandler.class)
  private String styleJson;

  private Boolean isBuiltin;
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

  public String getDescription() {
    return description;
  }

  public void setDescription(String description) {
    this.description = description;
  }

  public String getCategory() {
    return category;
  }

  public void setCategory(String category) {
    this.category = category;
  }

  public String getGeometryType() {
    return geometryType;
  }

  public void setGeometryType(String geometryType) {
    this.geometryType = geometryType;
  }

  public String getStyleJson() {
    return styleJson;
  }

  public void setStyleJson(String styleJson) {
    this.styleJson = styleJson;
  }

  public Boolean getIsBuiltin() {
    return isBuiltin;
  }

  public void setIsBuiltin(Boolean isBuiltin) {
    this.isBuiltin = isBuiltin;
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
