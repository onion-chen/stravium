package com.gis.console.common.page;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.gis.console.entity.common.vo.PageResult;
import java.util.List;
import java.util.function.Function;

/** MyBatis-Plus IPage 到 PageResult 的转换工具。 */
public final class PageUtils {

  private PageUtils() {}

  public static <T> PageResult<T> of(IPage<T> page) {
    return new PageResult<>(page.getRecords(), page.getTotal(), page.getCurrent(), page.getSize());
  }

  public static <S, T> PageResult<T> of(IPage<S> page, Function<S, T> mapper) {
    List<T> list = page.getRecords().stream().map(mapper).toList();
    return new PageResult<>(list, page.getTotal(), page.getCurrent(), page.getSize());
  }
}
