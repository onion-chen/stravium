package com.onion.codelab.service.open;

import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.entity.open.vo.PostDetail;
import com.onion.codelab.entity.open.vo.PostListItem;

/** 公开文章业务接口：只暴露已发布文章。 */
public interface PostPublicService {

  /**
   * 分页查询已发布文章。
   *
   * @param page 页码，非法值回落到 1
   * @param size 每页条数，非法值回落到 10 且不超过 50
   * @param tag 标签 slug，空白视为不过滤
   * @param q 关键词，空白视为不过滤
   * @return 分页结果
   */
  PageResult<PostListItem> listPublished(int page, int size, String tag, String q);

  /**
   * 按 slug 查询已发布文章详情，命中后浏览量自增 1。
   *
   * @param slug 文章 slug
   * @return 文章详情
   */
  PostDetail getPublishedBySlug(String slug);
}
