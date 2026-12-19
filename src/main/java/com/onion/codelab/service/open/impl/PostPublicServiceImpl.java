package com.onion.codelab.service.open.impl;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.SqlLikeUtils;
import com.onion.codelab.common.page.PageQuery;
import com.onion.codelab.common.page.PageUtils;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.entity.open.vo.PostDetail;
import com.onion.codelab.entity.open.vo.PostListItem;
import com.onion.codelab.mapper.open.PostReadMapper;
import com.onion.codelab.service.open.PostPublicService;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开文章业务：只暴露已发布文章，负责分页参数兜底与详情浏览量自增。 */
@Service
public class PostPublicServiceImpl implements PostPublicService {

  private final PostReadMapper postReadMapper;

  public PostPublicServiceImpl(PostReadMapper postReadMapper) {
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
  @Override
  @Transactional(readOnly = true)
  public PageResult<PostListItem> listPublished(int page, int size, String tag, String q) {
    // 公共分页：PageQuery 统一兜底页码/页大小，PageUtils 统一转 PageResult
    PageQuery query = PageQuery.of(page, size);
    IPage<PostListItem> result =
        postReadMapper.selectPublishedPage(
            query.toPage(), trimToNull(tag), SqlLikeUtils.escape(trimToNull(q)));
    return PageUtils.of(result);
  }

  /** 按 slug 查询已发布文章详情，命中后浏览量自增 1。 */
  @Override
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
