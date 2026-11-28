package com.onion.codelab;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
@MapperScan("com.onion.codelab")
public class OnionCodeLabApplication {

  public static void main(String[] args) {
    SpringApplication.run(OnionCodeLabApplication.class, args);
  }
}
