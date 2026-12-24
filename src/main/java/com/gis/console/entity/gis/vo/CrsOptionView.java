package com.gis.console.entity.gis.vo;

/**
 * 标准坐标系（CRS）选项视图，遵循 EPSG / OGC / GB/T 22021（CGCS2000）规范。
 *
 * @param srid EPSG 数字编号
 * @param code 标准授权编码，如 {@code EPSG:4490}
 * @param name 标准中文名称
 * @param englishName 标准英文名称
 * @param type 坐标系类型：{@code geographic}（地理坐标系）或 {@code projected}（投影坐标系）
 * @param group 分组标识（如 {@code common}、{@code cgcs2000_3deg_cm}）
 * @param groupLabel 分组中文名称
 * @param unit 坐标单位：{@code degree} 或 {@code metre}
 * @param zone 分带与中央子午线说明（可空）
 * @param areaOfUse 适用区域与代表城市说明
 * @param recommended 是否为常用推荐坐标系
 */
public record CrsOptionView(
    int srid,
    String code,
    String name,
    String englishName,
    String type,
    String group,
    String groupLabel,
    String unit,
    String zone,
    String areaOfUse,
    boolean recommended) {}
