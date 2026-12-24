package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

/** 地质岩性贴图与花纹素材实体（gis_core.gis_geology_textures）。 */
@TableName(value = "gis_core.gis_geology_textures", autoResultMap = true)
public class GisGeologyTexture {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private String code;
  private String name;
  private String lithologyCode;
  private Boolean isBuiltin;
  private String textureType;
  private String objectKey;
  private String svgPattern;
  private Double defaultUvScale;
  private OffsetDateTime createdAt;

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

  public String getCode() {
    return code;
  }

  public void setCode(String code) {
    this.code = code;
  }

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getLithologyCode() {
    return lithologyCode;
  }

  public void setLithologyCode(String lithologyCode) {
    this.lithologyCode = lithologyCode;
  }

  public Boolean getIsBuiltin() {
    return isBuiltin;
  }

  public void setIsBuiltin(Boolean isBuiltin) {
    this.isBuiltin = isBuiltin;
  }

  public String getTextureType() {
    return textureType;
  }

  public void setTextureType(String textureType) {
    this.textureType = textureType;
  }

  public String getObjectKey() {
    return objectKey;
  }

  public void setObjectKey(String objectKey) {
    this.objectKey = objectKey;
  }

  public String getSvgPattern() {
    return svgPattern;
  }

  public void setSvgPattern(String svgPattern) {
    this.svgPattern = svgPattern;
  }

  public Double getDefaultUvScale() {
    return defaultUvScale;
  }

  public void setDefaultUvScale(Double defaultUvScale) {
    this.defaultUvScale = defaultUvScale;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }
}
