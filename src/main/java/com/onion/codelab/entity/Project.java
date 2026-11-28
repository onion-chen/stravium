package com.onion.codelab.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.onion.codelab.mybatis.StringArrayTypeHandler;

@TableName("projects")
/** 项目实体：映射 projects 表，tech_stack 为 PostgreSQL text[]，需借助自定义类型处理器。 */
public class Project {

  @TableId(type = IdType.AUTO)
  private Long id;

  private String slug;
  private String name;
  private String summary;
  private String descriptionMd;
  private String coverUrl;

  @TableField(typeHandler = StringArrayTypeHandler.class)
  private String[] techStack;

  private String repoUrl;
  private String demoUrl;

  /** 排序值：数值越小越靠前。 */
  private Integer sortOrder;

  /** 是否精选：精选项目在列表中优先展示。 */
  private Boolean featured;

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
}
