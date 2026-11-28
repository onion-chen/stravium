package com.onion.codelab.mapper.open;

import com.onion.codelab.entity.open.vo.TagCount;
import java.util.List;
import org.apache.ibatis.annotations.Mapper;

@Mapper
/** 标签读模型数据访问：标签 + 已发布文章计数聚合在 Mapper.xml 中实现。 */
public interface TagReadMapper {

  /** 查询全部标签及已发布文章数量，按数量倒序。 */
  List<TagCount> selectTagCounts();
}
