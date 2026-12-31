package com.gis.console.entity.common.vo;

import java.util.Map;

/** 统一连通性探针响应（兼容旧版 {@code pong: true} 并附带下游服务状态）。 */
public record PingStatusView(boolean pong, Map<String, ServiceHealthStatus> services) {}
