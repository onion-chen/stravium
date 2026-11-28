package com.onion.codelab;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/** 应用启动入口：启用 Spring Boot 自动配置并扫描 MyBatis Mapper。 */
@SpringBootApplication
@MapperScan("com.onion.codelab.mapper")
public class OnionCodeLabApplication {

  public static void main(String[] args) {
    SpringApplication.run(OnionCodeLabApplication.class, args);
  }
}
