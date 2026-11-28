package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.util.List;

/** 项目写入入参：techStack 传字符串数组，落库为 text[]。 */
public class ProjectSaveRequest {

  @NotBlank(message = "slug 不能为空")
  @Size(max = 160, message = "slug 长度不能超过 160")
  private String slug;

  @NotBlank(message = "项目名不能为空")
  @Size(max = 120, message = "项目名长度不能超过 120")
  private String name;

  @NotBlank(message = "摘要不能为空")
  @Size(max = 500, message = "摘要长度不能超过 500")
  private String summary;

  @NotBlank(message = "描述不能为空")
  private String descriptionMd;

  @Size(max = 500, message = "封面地址长度不能超过 500")
  private String coverUrl;

  /** 技术栈标签，例如 ["Java","PostGIS"]。 */
  private List<String> techStack;

  @Size(max = 500, message = "仓库地址长度不能超过 500")
  private String repoUrl;

  @Size(max = 500, message = "演示地址长度不能超过 500")
  private String demoUrl;

  /** 排序值：越小越靠前，省略时按 0 处理。 */
  private Integer sortOrder;

  /** 是否精选，省略时按 false 处理。 */
  private Boolean featured;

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

  public List<String> getTechStack() {
    return techStack;
  }

  public void setTechStack(List<String> techStack) {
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
