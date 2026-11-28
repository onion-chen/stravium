package com.onion.codelab.mapper.open;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.entity.open.vo.PostDetail;
import com.onion.codelab.entity.open.vo.PostListItem;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

@Mapper
/** 公开文章读模型数据访问：join 足迹点、标签过滤、全文子串搜索与分页均在 Mapper.xml 中实现。 */
public interface PostReadMapper {

  /**
   * 分页查询已发布文章。
   *
   * @param page 分页参数（首个参数为 IPage，由分页插件自动补充 count 与 limit）
   * @param tag 标签 slug，为空表示不过滤
   * @param q 关键词，为空表示不过滤
   */
  IPage<PostListItem> selectPublishedPage(
      IPage<PostListItem> page, @Param("tag") String tag, @Param("q") String q);

  /** 按 slug 查询已发布文章详情，未命中返回 null。 */
  PostDetail selectPublishedBySlug(@Param("slug") String slug);

  /** 详情命中后自增浏览量。 */
  int incrementViewCount(@Param("id") Long id);
}
