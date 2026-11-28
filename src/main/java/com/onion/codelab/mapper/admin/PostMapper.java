package com.onion.codelab.mapper.admin;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.admin.Post;
import org.apache.ibatis.annotations.Mapper;

@Mapper
/** 文章数据访问：基于 MyBatis-Plus BaseMapper 提供通用 CRUD。 */
public interface PostMapper extends BaseMapper<Post> {}
