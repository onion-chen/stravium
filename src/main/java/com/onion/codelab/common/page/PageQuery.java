package com.onion.codelab.common.page;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;

/**
 * 公共分页入参：统一下发页码与页大小，避免各接口重复写一页套兜底逻辑。
 *
 * <p>页码非法回落到 1，页大小回落到 1..MAX_SIZE；转换后的值可直接用于 MyBatis-Plus 分页。
 */
public record PageQuery(int page, int size) {

  /** 默认页码。 */
  public static final int DEFAULT_PAGE = 1;

  /** 默认每页条数。 */
  public static final int DEFAULT_SIZE = 10;

  /** 单页最大条数，与分页插件上限保持一致。 */
  public static final int MAX_SIZE = 100;

  /** 由原始入参构建，自动把非法页码/页大小收敛到合法区间。 */
  public static PageQuery of(int page, int size) {
    int safePage = Math.max(page, DEFAULT_PAGE);
    int safeSize = Math.min(Math.max(size, 1), MAX_SIZE);
    return new PageQuery(safePage, safeSize);
  }

  /** 转换为 MyBatis-Plus 分页参数。 */
  public <T> Page<T> toPage() {
    return new Page<>(page, size);
  }
}
