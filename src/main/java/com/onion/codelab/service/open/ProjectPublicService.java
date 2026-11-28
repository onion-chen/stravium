package com.onion.codelab.service.open;

import com.onion.codelab.entity.open.vo.ProjectDetail;
import com.onion.codelab.entity.open.vo.ProjectItem;
import java.util.List;

/** 公开项目业务接口：列表（可选精选过滤）与详情查询。 */
public interface ProjectPublicService {

  /**
   * 查询项目列表。
   *
   * @param featured 为 true 时仅返回精选项目；false 或 null 视为不过滤
   * @return 项目列表
   */
  List<ProjectItem> list(Boolean featured);

  /**
   * 按 slug 查询项目详情，不存在时抛出 404 业务异常。
   *
   * @param slug 项目 slug
   * @return 项目详情
   */
  ProjectDetail getBySlug(String slug);
}
