package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.Project;
import com.onion.codelab.entity.admin.dto.ProjectSaveRequest;
import com.onion.codelab.entity.admin.vo.ProjectAdminView;
import com.onion.codelab.mapper.admin.ProjectMapper;
import com.onion.codelab.service.admin.ProjectAdminService;
import java.time.OffsetDateTime;
import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 管理端项目业务：tech_stack 以字符串数组读写（PostgreSQL text[]）。 */
@Service
public class ProjectAdminServiceImpl implements ProjectAdminService {

  private final ProjectMapper projectMapper;

  public ProjectAdminServiceImpl(ProjectMapper projectMapper) {
    this.projectMapper = projectMapper;
  }

  /** 新建项目，slug 冲突返回 40901。 */
  @Override
  @Transactional
  public ProjectAdminView create(ProjectSaveRequest request) {
    String slug = request.getSlug().trim();
    ensureSlugAvailable(slug, null);
    Project project = new Project();
    applyFields(project, request, slug);
    project.setUpdatedAt(OffsetDateTime.now());
    projectMapper.insert(project);
    return toView(project);
  }

  /** 更新项目，同样校验 slug 唯一（排除自身）。 */
  @Override
  @Transactional
  public ProjectAdminView update(long id, ProjectSaveRequest request) {
    // 走实体 updateById：text[] 依赖实体字段上的类型处理器，UpdateWrapper 参数不会带上它
    Project existing = requireProject(id);
    String slug = request.getSlug().trim();
    ensureSlugAvailable(slug, id);
    applyFields(existing, request, slug);
    existing.setUpdatedAt(OffsetDateTime.now());
    projectMapper.updateById(existing);
    return toView(projectMapper.selectById(id));
  }

  /** 删除项目。 */
  @Override
  @Transactional
  public void delete(long id) {
    requireProject(id);
    projectMapper.deleteById(id);
  }

  /** 把请求字段写入新实体。 */
  private static void applyFields(Project project, ProjectSaveRequest request, String slug) {
    project.setSlug(slug);
    project.setName(request.getName().trim());
    project.setSummary(request.getSummary().trim());
    project.setDescriptionMd(request.getDescriptionMd());
    project.setCoverUrl(trimToNull(request.getCoverUrl()));
    project.setTechStack(toTechStack(request.getTechStack()));
    project.setRepoUrl(trimToNull(request.getRepoUrl()));
    project.setDemoUrl(trimToNull(request.getDemoUrl()));
    project.setSortOrder(request.getSortOrder() == null ? 0 : request.getSortOrder());
    project.setFeatured(Boolean.TRUE.equals(request.getFeatured()));
  }

  /** 列表转数组并去空白项；null 视为空数组，满足列的非空约束。 */
  private static String[] toTechStack(List<String> techStack) {
    if (techStack == null) {
      return new String[0];
    }
    return techStack.stream()
        .filter(value -> value != null && !value.isBlank())
        .map(String::trim)
        .toArray(String[]::new);
  }

  /** 校验 slug 唯一。 */
  private void ensureSlugAvailable(String slug, Long excludeId) {
    LambdaQueryWrapper<Project> wrapper =
        new LambdaQueryWrapper<Project>().eq(Project::getSlug, slug);
    if (excludeId != null) {
      wrapper.ne(Project::getId, excludeId);
    }
    if (projectMapper.selectCount(wrapper) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "项目 slug 已被占用：" + slug);
    }
  }

  /** 按主键取项目，不存在返回 40401。 */
  private Project requireProject(long id) {
    Project project = projectMapper.selectById(id);
    if (project == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "项目不存在");
    }
    return project;
  }

  /** 实体转视图，text[] 转 List 便于前端渲染。 */
  private static ProjectAdminView toView(Project project) {
    ProjectAdminView view = new ProjectAdminView();
    view.setId(project.getId());
    view.setSlug(project.getSlug());
    view.setName(project.getName());
    view.setSummary(project.getSummary());
    view.setDescriptionMd(project.getDescriptionMd());
    view.setCoverUrl(project.getCoverUrl());
    view.setTechStack(project.getTechStack() == null ? List.of() : List.of(project.getTechStack()));
    view.setRepoUrl(project.getRepoUrl());
    view.setDemoUrl(project.getDemoUrl());
    view.setSortOrder(project.getSortOrder());
    view.setFeatured(project.getFeatured());
    view.setUpdatedAt(project.getUpdatedAt());
    return view;
  }

  /** 去首尾空白，空白串归一为 null。 */
  private static String trimToNull(String value) {
    if (value == null) {
      return null;
    }
    String trimmed = value.trim();
    return trimmed.isEmpty() ? null : trimmed;
  }
}
