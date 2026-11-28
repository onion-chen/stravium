package com.onion.codelab.mapper.admin;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.admin.Project;
import org.apache.ibatis.annotations.Mapper;

@Mapper
/** 项目数据访问：基于 MyBatis-Plus BaseMapper 提供通用 CRUD。 */
public interface ProjectMapper extends BaseMapper<Project> {}
