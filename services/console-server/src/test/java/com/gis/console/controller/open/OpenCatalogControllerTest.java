package com.gis.console.controller.open;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.GlobalExceptionHandler;
import com.gis.console.entity.gis.vo.GisCatalogFolderNodeView;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import com.gis.console.service.gis.GisLayerService;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class OpenCatalogControllerTest {

  private GisLayerService layerService;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    layerService = mock(GisLayerService.class);
    mvc =
        MockMvcBuilders.standaloneSetup(new OpenCatalogController(layerService))
            .setControllerAdvice(new GlobalExceptionHandler())
            .build();
  }

  @Test
  void missingApiKeyReturnsUnauthorized() throws Exception {
    when(layerService.getApiKeyCatalog(null, "tree", 1, 20, null, true, null, null))
        .thenThrow(new BizException(ErrorCode.UNAUTHORIZED, "请提供有效的访问密钥"));

    mvc.perform(get("/api/v1/open/catalog"))
        .andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.code").value(40101));
  }

  @Test
  void returnsTreeCatalogEnvelope() throws Exception {
    GisLayerPublicView svc =
        new GisLayerPublicView(
            1L,
            "img-a",
            "影像A",
            "imagery",
            "wms_wmts",
            "1.3.0",
            null,
            null,
            null,
            null,
            1,
            0,
            18,
            "/tiles/img-a/{z}/{x}/{y}.png?v=1",
            List.of("openlayers", "cesium"),
            10L,
            "影像专题");
    GisCatalogFolderNodeView folder =
        new GisCatalogFolderNodeView(10L, null, "影像专题", "/10/", 1, 0, List.of(svc), List.of());
    when(layerService.getApiKeyCatalog("gis_key", "tree", 1, 20, null, true, null, null))
        .thenReturn(
            new GisCatalogResponse(
                "tree", 1, 20, 50, 1, false, List.of(), List.of(folder), List.of()));

    mvc.perform(get("/api/v1/open/catalog").header("X-API-Key", "gis_key"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.data.mode").value("tree"))
        .andExpect(jsonPath("$.data.maxSize").value(50))
        .andExpect(jsonPath("$.data.hasMore").value(false))
        .andExpect(jsonPath("$.data.folders[0].name").value("影像专题"))
        .andExpect(jsonPath("$.data.folders[0].services[0].slug").value("img-a"));
  }

  @Test
  void returnsFlatCatalogEnvelopeWithFilters() throws Exception {
    GisLayerPublicView svc =
        new GisLayerPublicView(
            2L,
            "dem-b",
            "地形B",
            "terrain",
            "terrain",
            "1.0.0",
            null,
            null,
            null,
            null,
            1,
            0,
            16,
            "/terrain/dem-b/layer.json?v=1",
            List.of("cesium"),
            null,
            null);
    when(layerService.getApiKeyCatalog("gis_key", "flat", 2, 10, 5L, false, "terrain", "地形"))
        .thenReturn(
            new GisCatalogResponse(
                "flat", 2, 10, 50, 12, false, List.of(svc), List.of(), List.of()));

    mvc.perform(
            get("/api/v1/open/catalog")
                .header("X-API-Key", "gis_key")
                .param("mode", "flat")
                .param("page", "2")
                .param("size", "10")
                .param("folderId", "5")
                .param("includeSubfolders", "false")
                .param("serviceType", "terrain")
                .param("keyword", "地形"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.data.mode").value("flat"))
        .andExpect(jsonPath("$.data.page").value(2))
        .andExpect(jsonPath("$.data.size").value(10))
        .andExpect(jsonPath("$.data.total").value(12))
        .andExpect(jsonPath("$.data.services[0].slug").value("dem-b"))
        .andExpect(jsonPath("$.data.folders").isEmpty());
  }
}
