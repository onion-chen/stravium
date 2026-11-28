package com.onion.codelab.entity.admin;

import com.baomidou.mybatisplus.annotation.FieldStrategy;
import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.onion.codelab.mybatis.StringArrayTypeHandler;
import java.time.OffsetDateTime;

@TableName(value = "projects", autoResultMap = true)
/** 项目实体：映射 projects 表，tech_stack 为 PostgreSQL text[]，需借助自定义类型处理器。 */
public class Project {

  @TableId(type = IdType.AUTO)
  private Long id;

  private String slug;
  private String name;
  private String summary;
  private String descriptionMd;

  /** 封面地址：可空，更新时允许被清空，故写入策略为 ALWAYS。 */
  @TableField(updateStrategy = FieldStrategy.ALWAYS)
  private String coverUrl;

  @TableField(typeHandler = StringArrayTypeHandler.class)
  private String[] techStack;

  /** 仓库地址：可空，更新时允许被清空。 */
  @TableField(updateStrategy = FieldStrategy.ALWAYS)
  private String repoUrl;

  /** 演示地址：可空，更新时允许被清空。 */
  @TableField(updateStrategy = FieldStrategy.ALWAYS)
  private String demoUrl;

  /** 排序值：数值越小越靠前。 */
  private Integer sortOrder;

  /** 是否精选：精选项目在列表中优先展示。 */
  private Boolean featured;

  /** 创建时间：由数据库默认值填充，更新时不再回写。 */
  @TableField(updateStrategy = FieldStrategy.NEVER)
  private OffsetDateTime createdAt;

  /** 更新时间：管理端每次写操作显式刷新。 */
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

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getSummary() {
    return summary;
  }

  public void setSummary(String summary) {
    this.summary = summary;
  }

  public String getDescriptionMd() {
    return descriptionMd;
  }

  public void setDescriptionMd(String descriptionMd) {
    this.descriptionMd = descriptionMd;
  }

  public String getCoverUrl() {
    return coverUrl;
  }

  public void setCoverUrl(String coverUrl) {
    this.coverUrl = coverUrl;
  }

  public String[] getTechStack() {
    return techStack;
  }

  public void setTechStack(String[] techStack) {
    this.techStack = techStack;
  }

  public String getRepoUrl() {
    return repoUrl;
  }

  public void setRepoUrl(String repoUrl) {
    this.repoUrl = repoUrl;
  }

  public String getDemoUrl() {
    return demoUrl;
  }

  public void setDemoUrl(String demoUrl) {
    this.demoUrl = demoUrl;
  }

  public Integer getSortOrder() {
    return sortOrder;
  }

  public void setSortOrder(Integer sortOrder) {
    this.sortOrder = sortOrder;
  }

  public Boolean getFeatured() {
    return featured;
  }

  public void setFeatured(Boolean featured) {
    this.featured = featured;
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
