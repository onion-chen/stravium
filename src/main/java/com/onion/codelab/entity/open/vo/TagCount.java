package com.onion.codelab.entity.open.vo;

/** 标签统计：返回标签基本信息与已发布文章数量。 */
public class TagCount {

  private Long id;
  private String name;
  private String slug;

  /** 关联的已发布文章数，草稿不计入。 */
  private Long count;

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

  public Long getCount() {
    return count;
  }

  public void setCount(Long count) {
    this.count = count;
  }
}
