package com.gis.console.service.gis;

import com.gis.console.entity.gis.vo.GisOverviewView;

/** 工作台概览聚合统计服务。 */
public interface GisOverviewService {

  /** 汇总数据集、异步任务、图层计数及最近任务列表。 */
  GisOverviewView overview();
}
