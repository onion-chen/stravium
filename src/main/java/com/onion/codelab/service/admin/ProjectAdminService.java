package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.ProjectSaveRequest;
import com.onion.codelab.entity.admin.vo.ProjectAdminView;

/** 管理端项目业务接口：tech_stack 以字符串数组读写（PostgreSQL text[]）。 */
public interface ProjectAdminService {

  /**
   * 新建项目，slug 冲突返回 40901。
   *
   * @param request 项目保存请求
   * @return 新建后的项目视图
   */
  ProjectAdminView create(ProjectSaveRequest request);

  /**
   * 更新项目，同样校验 slug 唯一（排除自身）。
   *
   * @param id 项目主键
   * @param request 项目保存请求
   * @return 更新后的项目视图
   */
  ProjectAdminView update(long id, ProjectSaveRequest request);

  /**
   * 删除项目。
   *
   * @param id 项目主键
   */
  void delete(long id);
}
