package com.onion.codelab.service.internal;

/** 内部网关 auth_request 图层鉴权接口。 */
public interface InternalLayerAuthService {

  /**
   * 校验指定图层访问权限。
   *
   * @return 允许访问时返回图层所属 tenantId
   */
  long authorize(String layerSlug, String authorizationHeader, String apiKeyHeader);
}
