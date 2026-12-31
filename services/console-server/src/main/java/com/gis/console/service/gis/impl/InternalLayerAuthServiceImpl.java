package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.security.JwtService;
import com.gis.console.service.gis.GisApiKeyService;
import com.gis.console.service.gis.GisApiKeyService.ResolvedApiKey;
import com.gis.console.service.gis.InternalLayerAuthService;
import java.util.Objects;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 内部网关 auth_request 图层鉴权实现：管理员 JWT 放行，API Key 默认放行公开图层并按白名单校验私有图层，匿名仅放行公开图层。 */
@Service
public class InternalLayerAuthServiceImpl implements InternalLayerAuthService {

  private static final String BEARER_PREFIX = "Bearer ";

  private final GisLayerMapper layerMapper;
  private final JwtService jwtService;
  private final GisApiKeyService apiKeyService;

  public InternalLayerAuthServiceImpl(
      GisLayerMapper layerMapper, JwtService jwtService, GisApiKeyService apiKeyService) {
    this.layerMapper = layerMapper;
    this.jwtService = jwtService;
    this.apiKeyService = apiKeyService;
  }

  @Override
  @Transactional(readOnly = true)
  public long authorize(String layerSlug, String authorizationHeader, String apiKeyHeader) {
    if (layerSlug == null || layerSlug.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "layer 参数不能为空");
    }
    String ref = layerSlug.trim();
    GisLayer layer =
        layerMapper.selectOne(
            new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getSlug, ref).last("LIMIT 1"));
    if (layer == null && ref.matches("^[0-9]+$")) {
      layer = layerMapper.selectById(Long.parseLong(ref));
    }
    if (layer == null || !Boolean.TRUE.equals(layer.getEnabled())) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在或未启用");
    }
    long tenantId = layer.getTenantId() == null ? 0L : layer.getTenantId();
    if (authorizationHeader != null && authorizationHeader.startsWith(BEARER_PREFIX)) {
      String token = authorizationHeader.substring(BEARER_PREFIX.length()).trim();
      if (jwtService.parseUsername(token).isPresent()) {
        return tenantId;
      }
    }
    if (apiKeyHeader != null && !apiKeyHeader.isBlank()) {
      ResolvedApiKey key =
          apiKeyService
              .verify(apiKeyHeader)
              .orElseThrow(() -> new BizException(ErrorCode.UNAUTHORIZED, "访问密钥无效或已过期"));
      if (!Objects.equals(key.tenantId(), tenantId)) {
        throw new BizException(ErrorCode.FORBIDDEN, "无权访问该数据服务");
      }
      if (!apiKeyService.isLayerAuthorized(key, layer)) {
        throw new BizException(ErrorCode.FORBIDDEN, "当前访问密钥未授权该数据服务");
      }
      return tenantId;
    }
    if ("public".equals(layer.getVisibility())) {
      return tenantId;
    }
    throw new BizException(ErrorCode.UNAUTHORIZED, "访问私有服务需要有效的登录令牌或访问密钥");
  }
}
