package com.gis.console.controller.internal;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.gis.console.common.ClientIpResolver;
import com.gis.console.common.GlobalExceptionHandler;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.security.JwtService;
import com.gis.console.service.gis.GisApiKeyService;
import com.gis.console.service.gis.GisApiKeyService.ResolvedApiKey;
import com.gis.console.service.gis.impl.InternalLayerAuthServiceImpl;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class InternalLayerAuthControllerTest {

  private GisLayerMapper layerMapper;
  private JwtService jwtService;
  private GisApiKeyService apiKeyService;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    layerMapper = mock(GisLayerMapper.class);
    jwtService = mock(JwtService.class);
    apiKeyService = mock(GisApiKeyService.class);
    InternalLayerAuthServiceImpl authService =
        new InternalLayerAuthServiceImpl(layerMapper, jwtService, apiKeyService);
    InternalLayerAuthController controller =
        new InternalLayerAuthController(authService, new ClientIpResolver("127.0.0.0/8"));
    mvc =
        MockMvcBuilders.standaloneSetup(controller)
            .setControllerAdvice(new GlobalExceptionHandler())
            .build();
  }

  @Test
  void rejectsUntrustedCaller() throws Exception {
    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "public-layer")
                .with(req -> {
                  req.setRemoteAddr("10.0.0.99");
                  return req;
                }))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.code").value(40301));
  }

  @Test
  void allowsPublicLayerWithoutCredentials() throws Exception {
    when(layerMapper.selectOne(any())).thenReturn(buildLayer("public-layer", "public", 7L, true));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "public-layer")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "7"));
  }

  @Test
  void privateLayerRequiresValidJwtOrAuthorizedApiKey() throws Exception {
    GisLayer secretLayer = buildLayer("secret-layer", "private", 3L, true);
    secretLayer.setId(50L);
    ResolvedApiKey goodKey = new ResolvedApiKey(1L, 3L, false, Set.of(50L), Set.of());
    ResolvedApiKey deniedKey = new ResolvedApiKey(2L, 3L, false, Set.of(99L), Set.of());

    when(layerMapper.selectOne(any())).thenReturn(secretLayer);
    when(jwtService.parseUsername("good-jwt")).thenReturn(Optional.of("admin"));
    when(apiKeyService.verify("good-key")).thenReturn(Optional.of(goodKey));
    when(apiKeyService.isLayerAuthorized(goodKey, secretLayer)).thenReturn(true);
    when(apiKeyService.verify("denied-key")).thenReturn(Optional.of(deniedKey));
    when(apiKeyService.isLayerAuthorized(deniedKey, secretLayer)).thenReturn(false);
    when(apiKeyService.verify("bad-key")).thenReturn(Optional.empty());

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .header("Authorization", "Bearer good-jwt")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "3"));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .header("X-API-Key", "good-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "3"));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .header("X-API-Key", "denied-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.code").value(40301));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .header("X-API-Key", "bad-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));
  }

  @Test
  void allowsPublicLayerWithValidApiKeyAndRejectsInvalidOrCrossTenantApiKey() throws Exception {
    GisLayer publicLayer = buildLayer("public-layer", "public", 0L, true);
    publicLayer.setId(60L);
    ResolvedApiKey validSameTenantKey = new ResolvedApiKey(3L, 0L, false, Set.of(), Set.of());
    ResolvedApiKey crossTenantKey = new ResolvedApiKey(4L, 9L, false, Set.of(), Set.of());

    when(layerMapper.selectOne(any())).thenReturn(publicLayer);
    when(apiKeyService.verify("valid-key")).thenReturn(Optional.of(validSameTenantKey));
    when(apiKeyService.isLayerAuthorized(validSameTenantKey, publicLayer)).thenReturn(true);
    when(apiKeyService.verify("cross-tenant-key")).thenReturn(Optional.of(crossTenantKey));
    when(apiKeyService.verify("bad-key")).thenReturn(Optional.empty());

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "public-layer")
                .header("X-API-Key", "valid-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "0"));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "public-layer")
                .header("X-API-Key", "cross-tenant-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.code").value(40301));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "public-layer")
                .header("X-API-Key", "bad-key")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));
  }

  @Test
  void authorizesGeologyLayerByNumericIdAndOriginalUri() throws Exception {
    GisLayer geoLayer = buildLayer("site-geology", "private", 5L, true);
    geoLayer.setId(401L);
    when(layerMapper.selectOne(any())).thenReturn(null);
    when(layerMapper.selectById(401L)).thenReturn(geoLayer);
    when(jwtService.parseUsername("geo-jwt")).thenReturn(Optional.of("admin"));

    mvc.perform(
            get("/internal/auth/check-layer")
                .header("X-Original-URI", "/geology/401/manifest.json?v=1")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));

    mvc.perform(
            get("/internal/auth/check-layer")
                .header("X-Original-URI", "/geology/401/strata/0_Q4ml.glb")
                .header("Authorization", "Bearer geo-jwt")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "5"));

    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "401")
                .header("Authorization", "Bearer geo-jwt")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Tenant-Id", "5"));
  }

  private static GisLayer buildLayer(
      String slug, String visibility, long tenantId, boolean enabled) {
    GisLayer layer = new GisLayer();
    layer.setSlug(slug);
    layer.setVisibility(visibility);
    layer.setTenantId(tenantId);
    layer.setEnabled(enabled);
    return layer;
  }
}
