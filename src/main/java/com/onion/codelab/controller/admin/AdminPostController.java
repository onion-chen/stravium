package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.LocationSaveRequest;
import com.onion.codelab.entity.admin.dto.PostSaveRequest;
import com.onion.codelab.entity.admin.vo.LocationView;
import com.onion.codelab.entity.admin.vo.PostAdminDetail;
import com.onion.codelab.entity.admin.vo.PostAdminItem;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.service.admin.PostAdminService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端文章接口：需 Bearer 令牌，覆盖全状态分页、写入、发布/下线、删除与足迹点设置。 */
@RestController
@RequestMapping("/api/v1/admin/posts")
public class AdminPostController {

  private final PostAdminService postAdminService;

  public AdminPostController(PostAdminService postAdminService) {
    this.postAdminService = postAdminService;
  }

  /** 全状态分页：status/q/tag 均可选。 */
  @GetMapping
  public ApiResponse<PageResult<PostAdminItem>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String status,
      @RequestParam(required = false) String q,
      @RequestParam(required = false) String tag) {
    return ApiResponse.ok(postAdminService.list(page, size, status, q, tag));
  }

  /** 新建文章：默认草稿。 */
  @PostMapping
  public ApiResponse<PostAdminDetail> create(@Valid @RequestBody PostSaveRequest request) {
    return ApiResponse.ok(postAdminService.create(request));
  }

  /** 文章详情：含正文与标签名。 */
  @GetMapping("/{id}")
  public ApiResponse<PostAdminDetail> detail(@PathVariable long id) {
    return ApiResponse.ok(postAdminService.detail(id));
  }

  /** 更新文章：正文、元信息与标签全量覆盖。 */
  @PutMapping("/{id}")
  public ApiResponse<PostAdminDetail> update(
      @PathVariable long id, @Valid @RequestBody PostSaveRequest request) {
    return ApiResponse.ok(postAdminService.update(id, request));
  }

  /** 发布：置 published 并写入 published_at。 */
  @PatchMapping("/{id}/publish")
  public ApiResponse<PostAdminDetail> publish(@PathVariable long id) {
    return ApiResponse.ok(postAdminService.publish(id));
  }

  /** 下线：置 draft 并清空 published_at。 */
  @PatchMapping("/{id}/unpublish")
  public ApiResponse<PostAdminDetail> unpublish(@PathVariable long id) {
    return ApiResponse.ok(postAdminService.unpublish(id));
  }

  /** 删除文章。 */
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable long id) {
    postAdminService.delete(id);
    return ApiResponse.ok(null);
  }

  /** 设置足迹点：post_locations 按 post_id upsert，geom 由触发器生成。 */
  @PutMapping("/{id}/location")
  public ApiResponse<LocationView> upsertLocation(
      @PathVariable long id, @Valid @RequestBody LocationSaveRequest request) {
    return ApiResponse.ok(postAdminService.upsertLocation(id, request));
  }
}
