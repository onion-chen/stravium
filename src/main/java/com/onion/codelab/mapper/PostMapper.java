package com.onion.codelab.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.Post;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PostMapper extends BaseMapper<Post> {}
