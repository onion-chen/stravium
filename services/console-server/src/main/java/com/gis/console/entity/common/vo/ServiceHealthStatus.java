package com.gis.console.entity.common.vo;

/** 单个子服务的连通状态视图。 */
public record ServiceHealthStatus(boolean online, String status, long latencyMs, String error) {

  /** 构建在线状态。 */
  public static ServiceHealthStatus up(long latencyMs) {
    return new ServiceHealthStatus(true, "up", latencyMs, null);
  }

  /** 构建离线/异常状态。 */
  public static ServiceHealthStatus down(long latencyMs, String error) {
    return new ServiceHealthStatus(false, "down", latencyMs, error);
  }
}
