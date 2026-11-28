package com.onion.codelab.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.onion.codelab.entity.PostLocation;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PostLocationMapper extends BaseMapper<PostLocation> {}
