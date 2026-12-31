package com.gis.console;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/** GIS 地理信息管理平台控制面启动入口。 */
@SpringBootApplication
@MapperScan("com.gis.console.mapper")
public class GisConsoleApplication {

  public static void main(String[] args) {
    SpringApplication.run(GisConsoleApplication.class, args);
  }
}
