package com.gis.console.config;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** MyBatis-Plus 配置：注册 PostgreSQL 方言分页插件，单页上限 100 条。 */
@Configuration
public class MybatisPlusConfig {

  private static final long MAX_PAGE_SIZE = 100L;

  @Bean
  public MybatisPlusInterceptor mybatisPlusInterceptor() {
    MybatisPlusInterceptor interceptor = new MybatisPlusInterceptor();
    PaginationInnerInterceptor pagination = new PaginationInnerInterceptor(DbType.POSTGRE_SQL);
    pagination.setOverflow(false);
    pagination.setMaxLimit(MAX_PAGE_SIZE);
    interceptor.addInnerInterceptor(pagination);
    return interceptor;
  }
}
