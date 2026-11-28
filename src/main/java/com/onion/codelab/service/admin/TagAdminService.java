package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.TagSaveRequest;
import com.onion.codelab.entity.admin.vo.TagAdminView;

/** 管理端标签业务接口：名称与 slug 均需全局唯一，删除依赖外键级联清理 post_tags。 */
public interface TagAdminService {

  /**
   * 新建标签。
   *
   * @param request 标签保存请求
   * @return 新建后的标签视图
   */
  TagAdminView create(TagSaveRequest request);

  /**
   * 更新标签名称与 slug。
   *
   * @param id 标签主键
   * @param request 标签保存请求
   * @return 更新后的标签视图
   */
  TagAdminView update(long id, TagSaveRequest request);

  /**
   * 删除标签：关联的文章-标签记录由数据库 ON DELETE CASCADE 清理。
   *
   * @param id 标签主键
   */
  void delete(long id);
}
