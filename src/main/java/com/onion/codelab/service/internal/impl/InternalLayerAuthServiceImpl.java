package com.onion.codelab.service.internal.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.GisLayer;
import com.onion.codelab.mapper.admin.GisLayerMapper;
import com.onion.codelab.security.JwtService;
import com.onion.codelab.service.admin.GisApiKeyAdminService;
import com.onion.codelab.service.internal.InternalLayerAuthService;
import java.util.Optional;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 内部网关 {@code auth_request} 图层鉴权实现。
 *
 * <p>公开且已启用的图层直接放行；私有图层支持 Bearer JWT（控制台）或 X-API-Key（QGIS/ArcGIS/第三方系统）校验。
 */
@Service
public class InternalLayerAuthServiceImpl implements InternalLayerAuthService {

  private static final String BEARER_PREFIX = "Bearer ";

  private final GisLayerMapper layerMapper;
  private final JwtService jwtService;
  private final GisApiKeyAdminService apiKeyService;

  public InternalLayerAuthServiceImpl(
      GisLayerMapper layerMapper, JwtService jwtService, GisApiKeyAdminService apiKeyService) {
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
    GisLayer layer =
        layerMapper.selectOne(
            new LambdaQueryWrapper<GisLayer>()
                .eq(GisLayer::getSlug, layerSlug.trim())
                .last("LIMIT 1"));
    if (layer == null || !Boolean.TRUE.equals(layer.getEnabled())) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在或未启用");
    }
    long tenantId = layer.getTenantId() == null ? 0L : layer.getTenantId();
    if ("public".equals(layer.getVisibility())) {
      return tenantId;
    }

    // 私有图层：优先尝试 Bearer JWT
    if (authorizationHeader != null && authorizationHeader.startsWith(BEARER_PREFIX)) {
      String token = authorizationHeader.substring(BEARER_PREFIX.length()).trim();
      if (jwtService.parseUsername(token).isPresent()) {
        return tenantId;
      }
    }
    // 其次尝试长期 API Key（供 QGIS / ArcGIS 等桌面端使用）
    if (apiKeyHeader != null && !apiKeyHeader.isBlank()) {
      Optional<Long> keyTenant = apiKeyService.verifyAndGetTenantId(apiKeyHeader);
      if (keyTenant.isPresent()) {
        if (!keyTenant.get().equals(tenantId)) {
          throw new BizException(ErrorCode.FORBIDDEN, "无权访问该租户图层");
        }
        return tenantId;
      }
    }
    throw new BizException(ErrorCode.UNAUTHORIZED, "访问私有图层需要有效 JWT 或 API Key");
  }
}
