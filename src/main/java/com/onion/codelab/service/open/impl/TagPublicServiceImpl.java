package com.onion.codelab.service.open.impl;

import com.onion.codelab.entity.open.vo.TagCount;
import com.onion.codelab.mapper.open.TagReadMapper;
import com.onion.codelab.service.open.TagPublicService;
import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开标签业务：返回标签及其已发布文章计数。 */
@Service
public class TagPublicServiceImpl implements TagPublicService {

  private final TagReadMapper tagReadMapper;

  public TagPublicServiceImpl(TagReadMapper tagReadMapper) {
    this.tagReadMapper = tagReadMapper;
  }

  /** 查询全部标签与已发布文章数量，按数量倒序。 */
  @Override
  @Transactional(readOnly = true)
  public List<TagCount> listTagCounts() {
    return tagReadMapper.selectTagCounts();
  }
}
