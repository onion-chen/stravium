package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

/** 数据处理工具箱工作目录配置实体（gis_core.gis_toolbox_settings）。 */
@TableName("gis_core.gis_toolbox_settings")
public class GisToolboxSetting {

  @TableId(type = IdType.AUTO)
  private Long id;

  private Long tenantId;
  private String dataDir;
  private Boolean autoCreateSubdirs;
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

  public String getDataDir() {
    return dataDir;
  }

  public void setDataDir(String dataDir) {
    this.dataDir = dataDir;
  }

  public Boolean getAutoCreateSubdirs() {
    return autoCreateSubdirs;
  }

  public void setAutoCreateSubdirs(Boolean autoCreateSubdirs) {
    this.autoCreateSubdirs = autoCreateSubdirs;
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
