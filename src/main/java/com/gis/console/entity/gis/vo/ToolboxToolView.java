package com.gis.console.entity.gis.vo;

import java.util.List;
import java.util.Map;

/** 数据处理工具箱工具目录项视图。 */
public record ToolboxToolView(
    String toolType,
    String name,
    String group,
    String groupLabel,
    String outputCategory,
    String description,
    List<String> supportedInputModes,
    List<String> acceptedExtensions,
    boolean supportsMultiInput,
    Map<String, Object> defaultParams) {}
