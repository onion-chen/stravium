package com.gis.console.entity.gis;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.gis.console.mybatis.PgJsonbTypeHandler;
import java.time.OffsetDateTime;

/** Transactional Outbox 投递表实体（gis_core.gis_outbox）。 */
@TableName(value = "gis_core.gis_outbox", autoResultMap = true)
public class GisOutbox {

  @TableId(type = IdType.AUTO)
  private Long id;

  private String queueName;

  @TableField(typeHandler = PgJsonbTypeHandler.class)
  private String payloadJson;

  private String traceId;
  private String status;
  private Integer retryCount;
  private OffsetDateTime nextRetryAt;
  private OffsetDateTime createdAt;
  private OffsetDateTime sentAt;

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public String getQueueName() {
    return queueName;
  }

  public void setQueueName(String queueName) {
    this.queueName = queueName;
  }

  public String getPayloadJson() {
    return payloadJson;
  }

  public void setPayloadJson(String payloadJson) {
    this.payloadJson = payloadJson;
  }

  public String getTraceId() {
    return traceId;
  }

  public void setTraceId(String traceId) {
    this.traceId = traceId;
  }

  public String getStatus() {
    return status;
  }

  public void setStatus(String status) {
    this.status = status;
  }

  public Integer getRetryCount() {
    return retryCount;
  }

  public void setRetryCount(Integer retryCount) {
    this.retryCount = retryCount;
  }

  public OffsetDateTime getNextRetryAt() {
    return nextRetryAt;
  }

  public void setNextRetryAt(OffsetDateTime nextRetryAt) {
    this.nextRetryAt = nextRetryAt;
  }

  public OffsetDateTime getCreatedAt() {
    return createdAt;
  }

  public void setCreatedAt(OffsetDateTime createdAt) {
    this.createdAt = createdAt;
  }

  public OffsetDateTime getSentAt() {
    return sentAt;
  }

  public void setSentAt(OffsetDateTime sentAt) {
    this.sentAt = sentAt;
  }
}
