package com.onion.codelab.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.dto.PageResult;
import com.onion.codelab.dto.PostDetail;
import com.onion.codelab.dto.PostListItem;
import com.onion.codelab.mapper.PostReadMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开文章业务：只暴露已发布文章，负责分页参数兜底与详情浏览量自增。 */
@Service
public class PostPublicService {

  /** 单页最大条数，与分页插件上限保持一致。 */
  private static final int MAX_PAGE_SIZE = 50;

  private final PostReadMapper postReadMapper;

  public PostPublicService(PostReadMapper postReadMapper) {
    this.postReadMapper = postReadMapper;
  }

  /**
   * 分页查询已发布文章。
   *
   * @param page 页码，非法值回落到 1
   * @param size 每页条数，非法值回落到 10 且不超过 50
   * @param tag 标签 slug，空白视为不过滤
   * @param q 关键词，空白视为不过滤
   */
  @Transactional(readOnly = true)
  public PageResult<PostListItem> listPublished(int page, int size, String tag, String q) {
    // 入参兜底：即使调用方传入 0/负数/超大值也不会产生非法 SQL
    int safePage = Math.max(page, 1);
    int safeSize = Math.min(Math.max(size, 1), MAX_PAGE_SIZE);
    Page<PostListItem> pageParam = new Page<>(safePage, safeSize);
    IPage<PostListItem> result =
        postReadMapper.selectPublishedPage(pageParam, trimToNull(tag), trimToNull(q));
    return new PageResult<>(result.getRecords(), result.getTotal(), safePage, safeSize);
  }

  /** 按 slug 查询已发布文章详情，命中后浏览量自增 1。 */
  @Transactional
  public PostDetail getPublishedBySlug(String slug) {
    PostDetail detail = postReadMapper.selectPublishedBySlug(slug);
    if (detail == null) {
      throw new BizException(ErrorCode.NOT_FOUND);
    }
    postReadMapper.incrementViewCount(detail.getId());
    // 同步返回值，避免调用方读到自增前的旧计数
    long current = detail.getViewCount() == null ? 0L : detail.getViewCount();
    detail.setViewCount(current + 1);
    return detail;
  }

  /** 去除首尾空白，空白字符串统一转为 null，便于 Mapper.xml 中的 if 判断。 */
  private static String trimToNull(String value) {
    if (value == null) {
      return null;
    }
    String trimmed = value.trim();
    return trimmed.isEmpty() ? null : trimmed;
  }
}
