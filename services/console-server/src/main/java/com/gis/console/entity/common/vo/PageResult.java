package com.gis.console.entity.common.vo;

import java.util.List;

/** 统一分页对象：{list, total, page, size}。 */
public record PageResult<T>(List<T> list, long total, long page, long size) {}
