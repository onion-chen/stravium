package com.onion.codelab.service.open;

import com.onion.codelab.entity.vo.TagCount;
import com.onion.codelab.mapper.open.TagReadMapper;
import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开标签业务：返回标签及其已发布文章计数。 */
@Service
public class TagPublicService {

  private final TagReadMapper tagReadMapper;

  public TagPublicService(TagReadMapper tagReadMapper) {
    this.tagReadMapper = tagReadMapper;
  }

  /** 查询全部标签与已发布文章数量，按数量倒序。 */
  @Transactional(readOnly = true)
  public List<TagCount> listTagCounts() {
    return tagReadMapper.selectTagCounts();
  }
}
