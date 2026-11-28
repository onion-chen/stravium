package com.onion.codelab.entity.admin.vo;

/** 上传结果：url 为可直接访问的相对地址 /uploads/&lt;uuid&gt;.&lt;ext&gt;。 */
public class UploadResult {

  private String url;

  public UploadResult() {}

  public UploadResult(String url) {
    this.url = url;
  }

  public String getUrl() {
    return url;
  }

  public void setUrl(String url) {
    this.url = url;
  }
}
