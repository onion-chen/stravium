package com.onion.codelab.common.page;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.entity.common.vo.PageResult;
import java.util.List;
import java.util.function.Function;

/** 公共分页出参转换：统一把 MyBatis-Plus 分页结果转成 {@link PageResult}。 */
public final class PageUtils {

  private PageUtils() {}

  /** 记录类型一致时的直接转换。 */
  public static <T> PageResult<T> of(IPage<T> page) {
    return new PageResult<>(page.getRecords(), page.getTotal(), current(page), size(page));
  }

  /** 记录类型需映射（如实体转视图）时使用，分页元信息沿用源页。 */
  public static <S, T> PageResult<T> of(IPage<S> page, Function<S, T> mapper) {
    List<T> mapped = page.getRecords().stream().map(mapper).toList();
    return new PageResult<>(mapped, page.getTotal(), current(page), size(page));
  }

  private static int current(IPage<?> page) {
    return (int) page.getCurrent();
  }

  private static int size(IPage<?> page) {
    return (int) page.getSize();
  }
}
