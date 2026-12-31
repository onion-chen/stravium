package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** 工具箱数据工作目录中的文件或文件夹条目视图。 */
public record ToolboxFileEntryView(
    String name,
    String relativePath,
    boolean directory,
    long sizeBytes,
    OffsetDateTime lastModified,
    String extension) {}
