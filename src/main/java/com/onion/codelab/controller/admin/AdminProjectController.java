package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.ProjectSaveRequest;
import com.onion.codelab.entity.admin.vo.ProjectAdminView;
import com.onion.codelab.service.admin.ProjectAdminService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端项目接口：增、改、删。 */
@RestController
@RequestMapping("/api/v1/admin/projects")
public class AdminProjectController {

  private final ProjectAdminService projectAdminService;

  public AdminProjectController(ProjectAdminService projectAdminService) {
    this.projectAdminService = projectAdminService;
  }

  /** 新建项目，tech_stack 传字符串数组。 */
  @PostMapping
  public ApiResponse<ProjectAdminView> create(@Valid @RequestBody ProjectSaveRequest request) {
    return ApiResponse.ok(projectAdminService.create(request));
  }

  /** 更新项目。 */
  @PutMapping("/{id}")
  public ApiResponse<ProjectAdminView> update(
      @PathVariable long id, @Valid @RequestBody ProjectSaveRequest request) {
    return ApiResponse.ok(projectAdminService.update(id, request));
  }

  /** 删除项目。 */
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable long id) {
    projectAdminService.delete(id);
    return ApiResponse.ok(null);
  }
}
