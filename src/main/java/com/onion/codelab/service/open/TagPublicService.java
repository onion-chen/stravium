package com.onion.codelab.service.open;

import com.onion.codelab.entity.open.vo.TagCount;
import java.util.List;

/** 公开标签业务接口：返回标签及其已发布文章计数。 */
public interface TagPublicService {

  /**
   * 查询全部标签与已发布文章数量，按数量倒序。
   *
   * @return 标签计数列表
   */
  List<TagCount> listTagCounts();
}
