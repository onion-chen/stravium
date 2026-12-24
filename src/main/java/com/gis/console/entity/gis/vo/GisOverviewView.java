package com.gis.console.entity.gis.vo;

import java.util.List;
import java.util.Map;

/** 工作台概览聚合统计视图（GET /api/v1/admin/overview）。 */
public record GisOverviewView(
    DatasetStats datasets, JobStats jobs, LayerStats layers, List<GisJobView> recentJobs) {

  /** 数据集总量、按状态统计与按五类资产统计。 */
  public record DatasetStats(
      long total, long ready, long processing, long failed, Map<String, Long> byCategory) {}

  /** 异步任务活跃数（pending + running）与失败数。 */
  public record JobStats(long active, long failed) {}

  /** 发布图层总数与公开图层数。 */
  public record LayerStats(long total, long publicCount) {}
}
