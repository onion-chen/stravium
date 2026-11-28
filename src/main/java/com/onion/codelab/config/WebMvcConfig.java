package com.onion.codelab.config;

import java.nio.file.Path;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.ResourceHandlerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * 静态资源配置：把 /uploads/** 暴露为 UPLOAD_DIR 下的文件，使上传接口返回的 URL 可直接访问。
 *
 * <p>只暴露上传目录，不开放任意文件系统路径。
 */
@Configuration
public class WebMvcConfig implements WebMvcConfigurer {

  private final String uploadDirLocation;

  public WebMvcConfig(@Value("${app.upload.dir:./uploads}") String uploadDir) {
    String location = Path.of(uploadDir).toAbsolutePath().normalize().toUri().toString();
    // 目录尚未创建时 toUri() 不带结尾斜杠，补一个避免资源解析失败
    this.uploadDirLocation = location.endsWith("/") ? location : location + "/";
  }

  @Override
  public void addResourceHandlers(ResourceHandlerRegistry registry) {
    registry.addResourceHandler("/uploads/**").addResourceLocations(uploadDirLocation);
  }
}
