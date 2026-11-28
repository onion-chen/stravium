package com.onion.codelab.entity.admin;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.OffsetDateTime;

@TableName("posts")
/** 文章实体：映射 posts 表，供 MyBatis-Plus 做增删改查。 */
public class Post {

  @TableId(type = IdType.AUTO)
  private Long id;

  private String slug;
  private String title;
  private String summary;
  private String contentMd;
  private String coverUrl;
  private String status;

  /** 发布时间：仅 published 状态有值，列表按此字段倒序。 */
  private OffsetDateTime publishedAt;

  /** 浏览量：详情接口命中后自增。 */
  private Long viewCount;

  /** 预计阅读分钟数：由写作端按 max(1, ceil(正文字符数 / 400)) 计算后落库。 */
  private Integer readingMinutes;

  /** 创建时间：由数据库默认值填充，业务代码不写。 */
  private OffsetDateTime createdAt;

  /** 更新时间：管理端每次写操作显式刷新，便于前台缓存失效判断。 */
  private OffsetDateTime updatedAt;

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public String getSlug() {
    return slug;
  }

  public void setSlug(String slug) {
    this.slug = slug;
  }

  public String getTitle() {
    return title;
  }

  public void setTitle(String title) {
    this.title = title;
  }

  public String getSummary() {
    return summary;
  }

  public void setSummary(String summary) {
    this.summary = summary;
  }

  public String getContentMd() {
    return contentMd;
  }

  public void setContentMd(String contentMd) {
    this.contentMd = contentMd;
  }

  public String getCoverUrl() {
    return coverUrl;
  }

  public void setCoverUrl(String coverUrl) {
    this.coverUrl = coverUrl;
  }

  public String getStatus() {
    return status;
  }

  public void setStatus(String status) {
    this.status = status;
  }

  public OffsetDateTime getPublishedAt() {
    return publishedAt;
  }

  public void setPublishedAt(OffsetDateTime publishedAt) {
    this.publishedAt = publishedAt;
  }

  public Long getViewCount() {
    return viewCount;
  }

  public void setViewCount(Long viewCount) {
    this.viewCount = viewCount;
  }

  public Integer getReadingMinutes() {
    return readingMinutes;
  }

  public void setReadingMinutes(Integer readingMinutes) {
    this.readingMinutes = readingMinutes;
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
