package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.util.List;

/**
 * 文章写入入参：新建与更新共用。
 *
 * <p>status 可省略，新建时默认 draft；发布/下线请走专用 PATCH 接口。tags 传标签名数组， 服务端按名 upsert 并重建关联。
 */
public class PostSaveRequest {

  @NotBlank(message = "slug 不能为空")
  @Size(max = 160, message = "slug 长度不能超过 160")
  private String slug;

  @NotBlank(message = "标题不能为空")
  @Size(max = 200, message = "标题长度不能超过 200")
  private String title;

  @NotBlank(message = "摘要不能为空")
  @Size(max = 500, message = "摘要长度不能超过 500")
  private String summary;

  @NotBlank(message = "正文不能为空")
  private String contentMd;

  @Size(max = 500, message = "封面地址长度不能超过 500")
  private String coverUrl;

  /** 文章状态：draft / published，省略时新建默认 draft。 */
  private String status;

  /** 标签名数组：为空表示不挂标签。 */
  private List<String> tags;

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

  public List<String> getTags() {
    return tags;
  }

  public void setTags(List<String> tags) {
    this.tags = tags;
  }
}
