package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

/** API Key 授权逻辑文件夹关联实体（public.gis_api_key_folders，复合主键）。 */
@TableName("gis_api_key_folders")
public class GisApiKeyFolder {

  private Long apiKeyId;
  private Long folderId;
  private OffsetDateTime createdAt;

  public Long getApiKeyId() {
    return apiKeyId;
  }

  public void setApiKeyId(Long apiKeyId) {
    this.apiKeyId = apiKeyId;
  }

  public Long getFolderId() {
    return folderId;
  }

  public void setFolderId(Long folderId) {
    this.folderId = folderId;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }
}
