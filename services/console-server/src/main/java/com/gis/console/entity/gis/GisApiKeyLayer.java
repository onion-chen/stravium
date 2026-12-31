package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

/** API Key 授权图层关联实体（public.gis_api_key_layers，复合主键）。 */
@TableName("gis_api_key_layers")
public class GisApiKeyLayer {

  private Long apiKeyId;
  private Long layerId;
  private OffsetDateTime createdAt;

  public Long getApiKeyId() {
    return apiKeyId;
  }

  public void setApiKeyId(Long apiKeyId) {
    this.apiKeyId = apiKeyId;
  }

  public Long getLayerId() {
    return layerId;
  }

  public void setLayerId(Long layerId) {
    this.layerId = layerId;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }
}
