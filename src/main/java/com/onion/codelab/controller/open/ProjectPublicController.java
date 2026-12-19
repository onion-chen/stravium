package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.open.vo.ProjectDetail;
import com.onion.codelab.entity.open.vo.ProjectItem;
import com.onion.codelab.service.open.ProjectPublicService;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 公开项目接口：项目列表与详情。 */
@RestController
@RequestMapping("/api/v1")
public class ProjectPublicController {

  private final ProjectPublicService projectPublicService;

  public ProjectPublicController(ProjectPublicService projectPublicService) {
    this.projectPublicService = projectPublicService;
  }

  /** 项目列表：featured=true 时仅返回精选项目，排序为 featured desc, sort_order asc。 */
  @GetMapping("/projects")
  public ApiResponse<List<ProjectItem>> list(@RequestParam(required = false) Boolean featured) {
    return ApiResponse.ok(projectPublicService.list(featured));
  }

  /** 项目详情：含 Markdown 描述，不存在返回 40401。 */
  @GetMapping("/projects/{slug}")
  public ApiResponse<ProjectDetail> detail(@PathVariable String slug) {
    return ApiResponse.ok(projectPublicService.getBySlug(slug));
  }
}
