package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.entity.open.vo.PostDetail;
import com.onion.codelab.entity.open.vo.PostListItem;
import com.onion.codelab.service.open.PostPublicService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 公开文章接口：列表分页与详情，仅返回已发布文章。 */
@RestController
@RequestMapping("/api/v1")
public class PostPublicController {

  private final PostPublicService postPublicService;

  public PostPublicController(PostPublicService postPublicService) {
    this.postPublicService = postPublicService;
  }

  /** 文章列表：支持标签过滤、关键词搜索与分页。 */
  @GetMapping("/posts")
  public ApiResponse<PageResult<PostListItem>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String tag,
      @RequestParam(required = false) String q) {
    return ApiResponse.ok(postPublicService.listPublished(page, size, tag, q));
  }

  /** 文章详情：命中后浏览量自增，不存在返回 40401。 */
  @GetMapping("/posts/{slug}")
  public ApiResponse<PostDetail> detail(@PathVariable String slug) {
    return ApiResponse.ok(postPublicService.getPublishedBySlug(slug));
  }
}
