package com.onion.codelab.entity.open.vo;

/** 项目列表项：不含 Markdown 描述，供列表展示。 */
public class ProjectItem {

  private Long id;
  private String slug;
  private String name;
  private String summary;
  private String coverUrl;

  /** 技术栈，对应 projects.tech_stack（text[]）。 */
  private String[] techStack;

  private String repoUrl;
  private String demoUrl;

  /** 是否精选。 */
  private Boolean featured;

  /** 排序值，数值越小越靠前。 */
  private Integer sortOrder;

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

  public Boolean getFeatured() {
    return featured;
  }

  public void setFeatured(Boolean featured) {
    this.featured = featured;
  }

  public Integer getSortOrder() {
    return sortOrder;
  }

  public void setSortOrder(Integer sortOrder) {
    this.sortOrder = sortOrder;
  }
}
