package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

/** 工具箱数据工作目录配置视图。 */
public record ToolboxSettingView(
    String dataDir,
    boolean exists,
    boolean writable,
    boolean autoCreateSubdirs,
    List<String> allowedRoots,
    Map<String, String> standardDirs,
    Long usableSpaceBytes,
    OffsetDateTime updatedAt) {}
