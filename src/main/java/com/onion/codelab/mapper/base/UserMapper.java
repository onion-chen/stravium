package com.onion.codelab.mapper.base;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.User;
import org.apache.ibatis.annotations.Mapper;

@Mapper
/** 管理员数据访问：基于 MyBatis-Plus BaseMapper 提供通用 CRUD。 */
public interface UserMapper extends BaseMapper<User> {}
