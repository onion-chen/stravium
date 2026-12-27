package com.gis.console.config;

import java.util.Arrays;
import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/** 数据处理工具箱工作目录与安全边界配置。 */
@Component
@ConfigurationProperties(prefix = "app.toolbox")
public class ToolboxProperties {

  private String defaultDataDir = "./data/toolbox";
  private String allowedRoots = "";
  private int maxBrowseEntries = 500;

  public String getDefaultDataDir() {
    return defaultDataDir;
  }

  public void setDefaultDataDir(String defaultDataDir) {
    this.defaultDataDir = defaultDataDir;
  }

  public String getAllowedRoots() {
    return allowedRoots;
  }

  public void setAllowedRoots(String allowedRoots) {
    this.allowedRoots = allowedRoots;
  }

  public int getMaxBrowseEntries() {
    return maxBrowseEntries;
  }

  public void setMaxBrowseEntries(int maxBrowseEntries) {
    this.maxBrowseEntries = maxBrowseEntries;
  }

  /** 将逗号分隔的允许根目录解析为非空列表。 */
  public List<String> parsedAllowedRoots() {
    if (allowedRoots == null || allowedRoots.isBlank()) {
      return List.of();
    }
    return Arrays.stream(allowedRoots.split(","))
        .map(String::trim)
        .filter(s -> !s.isEmpty())
        .toList();
  }
}
