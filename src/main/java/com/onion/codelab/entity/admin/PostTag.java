package com.onion.codelab.entity.admin;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

@TableName("post_tags")
/** 文章-标签关联实体：复合主键，故仅标注 post_id 为主键，tag_id 作为普通列参与插入。 */
public class PostTag {

  @TableId(value = "post_id", type = IdType.INPUT)
  private Long postId;

  private Long tagId;

  public Long getPostId() {
    return postId;
  }

  public void setPostId(Long postId) {
    this.postId = postId;
  }

  public Long getTagId() {
    return tagId;
  }

  public void setTagId(Long tagId) {
    this.tagId = tagId;
  }
}
