package com.onion.codelab.mapper.open;

import com.onion.codelab.entity.open.vo.ProjectDetail;
import com.onion.codelab.entity.open.vo.ProjectItem;
import java.util.List;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

@Mapper
/** 项目读模型数据访问：精选过滤与排序在 Mapper.xml 中实现。 */
public interface ProjectReadMapper {

  /** 查询项目列表；featured 为 true 时仅返回精选项目。 */
  List<ProjectItem> selectProjects(@Param("featured") Boolean featured);

  /** 按 slug 查询项目详情，未命中返回 null。 */
  ProjectDetail selectBySlug(@Param("slug") String slug);
}
