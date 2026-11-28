package com.onion.codelab.mapper.admin;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.admin.PostTag;
import org.apache.ibatis.annotations.Mapper;

@Mapper
/** 文章-标签关联数据访问：基于 MyBatis-Plus BaseMapper 提供通用 CRUD。 */
public interface PostTagMapper extends BaseMapper<PostTag> {}
