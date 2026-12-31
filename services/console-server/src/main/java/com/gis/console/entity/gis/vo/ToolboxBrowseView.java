package com.gis.console.entity.gis.vo;

import java.util.List;

/** 工具箱数据工作目录浏览结果视图。 */
public record ToolboxBrowseView(
    String dataDir,
    String currentPath,
    String parentPath,
    boolean truncated,
    List<ToolboxFileEntryView> entries) {}
