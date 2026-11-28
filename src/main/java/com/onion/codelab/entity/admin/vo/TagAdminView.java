package com.onion.codelab.entity.admin.vo;

/** 管理端标签视图。 */
public class TagAdminView {

  private Long id;
  private String name;
  private String slug;

  public TagAdminView() {}

  public TagAdminView(Long id, String name, String slug) {
    this.id = id;
    this.name = name;
    this.slug = slug;
  }

  public Long getId() {
    return id;
  }

  public void setId(Long id) {
    this.id = id;
  }

  public String getName() {
    return name;
  }

  public void setName(String name) {
    this.name = name;
  }

  public String getSlug() {
    return slug;
  }

  public void setSlug(String slug) {
    this.slug = slug;
  }
}
