package com.gis.console.controller.admin;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.gis.console.common.GlobalExceptionHandler;
import com.gis.console.entity.gis.vo.GeologyValidateView;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import com.gis.console.service.gis.GeologyBoreholeService;
import com.gis.console.service.gis.GeologyBoreholeService.TemplateFile;
import com.gis.console.service.gis.GisGeologySchemeService;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class GeologyControllerTest {

  @Test
  void downloadsTemplateAndValidatesDatasetViaJson() throws Exception {
    GeologyBoreholeService boreholeService = mock(GeologyBoreholeService.class);
    when(boreholeService.generateTemplate("zip"))
        .thenReturn(
            new TemplateFile("borehole-template.zip", "application/zip", new byte[] {1, 2}));
    when(boreholeService.validateDataset(eq(42L), eq(4326)))
        .thenReturn(
            new GeologyValidateView(
                true,
                4326,
                "WGS 84 地理坐标系 (EPSG:4326)",
                "zip",
                4,
                16,
                4,
                114.3,
                30.576,
                114.305,
                30.58,
                23.8,
                25.1,
                36.0,
                List.of(),
                List.of(),
                List.of()));

    MockMvc mvc =
        MockMvcBuilders.standaloneSetup(new GeologyController(boreholeService))
            .setControllerAdvice(new GlobalExceptionHandler())
            .build();

    mvc.perform(get("/api/v1/admin/geology/templates/zip"))
        .andExpect(status().isOk())
        .andExpect(
            header()
                .string(
                    "Content-Disposition",
                    org.hamcrest.Matchers.containsString("borehole-template.zip")))
        .andExpect(content().contentType("application/zip"));

    mvc.perform(
            post("/api/v1/admin/geology/validate")
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"datasetId\":42,\"srid\":4326}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.data.valid").value(true))
        .andExpect(jsonPath("$.data.boreholeCount").value(4));
  }

  @Test
  void listsAndCreatesGeologySchemes() throws Exception {
    GisGeologySchemeService schemeService = mock(GisGeologySchemeService.class);
    GisGeologySchemeView view =
        new GisGeologySchemeView(1L, 0L, "标准地质纯色方案", "desc", true, true, List.of(), null, null);
    when(schemeService.list()).thenReturn(List.of(view));
    when(schemeService.create(any())).thenReturn(view);

    MockMvc mvc =
        MockMvcBuilders.standaloneSetup(new GeologySchemeController(schemeService))
            .setControllerAdvice(new GlobalExceptionHandler())
            .build();

    mvc.perform(get("/api/v1/admin/geology/schemes"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0))
        .andExpect(jsonPath("$.data[0].name").value("标准地质纯色方案"));

    mvc.perform(
            post("/api/v1/admin/geology/schemes")
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"name\":\"自定义方案\",\"rules\":[]}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value(0));
  }
}
