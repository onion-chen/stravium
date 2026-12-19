package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.TagSaveRequest;
import com.onion.codelab.entity.admin.vo.TagAdminView;
import com.onion.codelab.service.admin.TagAdminService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端标签接口：增、改、删。 */
@RestController
@RequestMapping("/api/v1/admin/tags")
public class AdminTagController {

  private final TagAdminService tagAdminService;

  public AdminTagController(TagAdminService tagAdminService) {
    this.tagAdminService = tagAdminService;
  }

  /** 新建标签，名称或 slug 重复返回 40901。 */
  @PostMapping
  public ApiResponse<TagAdminView> create(@Valid @RequestBody TagSaveRequest request) {
    return ApiResponse.ok(tagAdminService.create(request));
  }

  /** 更新标签。 */
  @PutMapping("/{id}")
  public ApiResponse<TagAdminView> update(
      @PathVariable long id, @Valid @RequestBody TagSaveRequest request) {
    return ApiResponse.ok(tagAdminService.update(id, request));
  }

  /** 删除标签，关联关系级联清理。 */
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable long id) {
    tagAdminService.delete(id);
    return ApiResponse.ok(null);
  }
}
