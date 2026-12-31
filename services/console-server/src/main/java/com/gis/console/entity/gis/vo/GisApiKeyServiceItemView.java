package com.gis.console.entity.gis.vo;

/** API Key 授权树中的单个已发布数据服务节点视图。 */
public record GisApiKeyServiceItemView(
    Long id,
    String slug,
    String name,
    String serviceType,
    String visibility,
    Boolean enabled,
    Long folderId) {}
