package com.onion.codelab.service.open.impl;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.open.vo.ProjectDetail;
import com.onion.codelab.entity.open.vo.ProjectItem;
import com.onion.codelab.mapper.open.ProjectReadMapper;
import com.onion.codelab.service.open.ProjectPublicService;
import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开项目业务：列表（可选精选过滤）与详情查询。 */
@Service
public class ProjectPublicServiceImpl implements ProjectPublicService {

  private final ProjectReadMapper projectReadMapper;

  public ProjectPublicServiceImpl(ProjectReadMapper projectReadMapper) {
    this.projectReadMapper = projectReadMapper;
  }

  /**
   * 查询项目列表。
   *
   * @param featured 为 true 时仅返回精选项目；false 或 null 视为不过滤
   */
  @Override
  @Transactional(readOnly = true)
  public List<ProjectItem> list(Boolean featured) {
    return projectReadMapper.selectProjects(Boolean.TRUE.equals(featured));
  }

  /** 按 slug 查询项目详情，不存在时抛出 404 业务异常。 */
  @Override
  @Transactional(readOnly = true)
  public ProjectDetail getBySlug(String slug) {
    ProjectDetail detail = projectReadMapper.selectBySlug(slug);
    if (detail == null) {
      throw new BizException(ErrorCode.NOT_FOUND);
    }
    return detail;
  }
}
