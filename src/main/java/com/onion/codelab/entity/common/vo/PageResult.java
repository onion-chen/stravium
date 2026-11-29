package com.onion.codelab.entity.common.vo;

import java.util.List;

/** 统一分页对象：对应 server/docs/05-接口设计文档.md §1.3 的 {list,total,page,size} 结构。 */
public class PageResult<T> {

  /** 当前页数据。 */
  private List<T> list;

  /** 满足条件的总记录数。 */
  private long total;

  /** 当前页码，从 1 开始。 */
  private int page;

  /** 每页条数。 */
  private int size;

  public PageResult() {}

  public PageResult(List<T> list, long total, int page, int size) {
    this.list = list;
    this.total = total;
    this.page = page;
    this.size = size;
  }

  public List<T> getList() {
    return list;
  }

  public void setList(List<T> list) {
    this.list = list;
  }

  public long getTotal() {
    return total;
  }

  public void setTotal(long total) {
    this.total = total;
  }

  public int getPage() {
    return page;
  }

  public void setPage(int page) {
    this.page = page;
  }

  public int getSize() {
    return size;
  }

  public void setSize(int size) {
    this.size = size;
  }
}
