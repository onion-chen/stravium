package com.onion.codelab.controller.internal;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.onion.codelab.common.ClientIpResolver;
import com.onion.codelab.common.GlobalExceptionHandler;
import com.onion.codelab.entity.admin.GisLayer;
import com.onion.codelab.mapper.admin.GisLayerMapper;
import com.onion.codelab.security.JwtService;
import com.onion.codelab.service.admin.GisApiKeyAdminService;
import com.onion.codelab.service.internal.impl.InternalLayerAuthServiceImpl;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class InternalLayerAuthControllerTest {

  private GisLayerMapper layerMapper;
  private JwtService jwtService;
  private GisApiKeyAdminService apiKeyService;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    layerMapper = mock(GisLayerMapper.class);
    jwtService = mock(JwtService.class);
    apiKeyService = mock(GisApiKeyAdminService.class);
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
    GisLayer layer = buildLayer("public-layer", "public", 7L, true);
    when(layerMapper.selectOne(any())).thenReturn(layer);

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
  void privateLayerRequiresValidJwtOrApiKey() throws Exception {
    GisLayer layer = buildLayer("secret-layer", "private", 3L, true);
    when(layerMapper.selectOne(any())).thenReturn(layer);
    when(jwtService.parseUsername("good-jwt")).thenReturn(Optional.of("admin"));
    when(apiKeyService.verifyAndGetTenantId("good-key")).thenReturn(Optional.of(3L));

    // 无凭证 -> 401
    mvc.perform(
            get("/internal/auth/check-layer")
                .param("layer", "secret-layer")
                .with(req -> {
                  req.setRemoteAddr("127.0.0.1");
                  return req;
                }))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));

    // 有效 JWT -> 200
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

    // 有效 API Key -> 200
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
