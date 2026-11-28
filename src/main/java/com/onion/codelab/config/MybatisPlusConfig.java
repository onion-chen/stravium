package com.onion.codelab.config;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** MyBatis-Plus 配置：注册分页插件，使 Mapper.xml 中以 IPage 为首参的方法自动执行 count 与 limit 改写。 */
@Configuration
public class MybatisPlusConfig {

  /** 单页最大条数，防止调用方传入超大 size 拖垮数据库。 */
  private static final long MAX_PAGE_SIZE = 100L;

  @Bean
  public MybatisPlusInterceptor mybatisPlusInterceptor() {
    MybatisPlusInterceptor interceptor = new MybatisPlusInterceptor();
    PaginationInnerInterceptor pagination = new PaginationInnerInterceptor(DbType.POSTGRE_SQL);
    // 页码超出总页数时返回空列表，而不是回到第一页
    pagination.setOverflow(false);
    pagination.setMaxLimit(MAX_PAGE_SIZE);
    interceptor.addInnerInterceptor(pagination);
    return interceptor;
  }
}
