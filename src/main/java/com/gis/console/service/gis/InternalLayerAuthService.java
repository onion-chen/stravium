package com.gis.console.service.gis;

/** 内部网关 auth_request 图层鉴权接口。 */
public interface InternalLayerAuthService {

  long authorize(String layerSlug, String authorizationHeader, String apiKeyHeader);
}
