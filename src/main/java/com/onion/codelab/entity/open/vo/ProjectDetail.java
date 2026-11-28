package com.onion.codelab.entity.open.vo;

/** 项目详情：在列表项字段基础上增加 Markdown 描述正文。 */
public class ProjectDetail extends ProjectItem {

  private String descriptionMd;

  public String getDescriptionMd() {
    return descriptionMd;
  }

  public void setDescriptionMd(String descriptionMd) {
    this.descriptionMd = descriptionMd;
  }
}
