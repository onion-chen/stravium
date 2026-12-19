package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.open.vo.TagCount;
import com.onion.codelab.service.open.TagPublicService;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 公开标签接口：标签及其已发布文章计数。 */
@RestController
@RequestMapping("/api/v1")
public class TagController {

  private final TagPublicService tagPublicService;

  public TagController(TagPublicService tagPublicService) {
    this.tagPublicService = tagPublicService;
  }

  /** 标签列表：按已发布文章数倒序。 */
  @GetMapping("/tags")
  public ApiResponse<List<TagCount>> list() {
    return ApiResponse.ok(tagPublicService.listTagCounts());
  }
}
