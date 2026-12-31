package com.gis.console.common.page;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;

/** 统一分页入参收敛：页码 ≥1，页大小 1–100，默认 1 / 10。 */
public record PageQuery(long page, long size) {

  public static final long DEFAULT_PAGE = 1L;
  public static final long DEFAULT_SIZE = 10L;
  public static final long MAX_SIZE = 100L;

  public static PageQuery of(int page, int size) {
    long safePage = page < 1 ? DEFAULT_PAGE : page;
    long safeSize = size < 1 ? DEFAULT_SIZE : Math.min(size, MAX_SIZE);
    return new PageQuery(safePage, safeSize);
  }

  public <T> Page<T> toPage() {
    return new Page<>(page, size);
  }
}
