package com.gis.console.config;

import static org.assertj.core.api.Assertions.assertThat;

import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.PathItem;
import io.swagger.v3.oas.models.servers.Server;
import org.junit.jupiter.api.Test;
import org.springdoc.core.customizers.OpenApiCustomizer;

/** {@link OpenApiConfig} 单元测试。 */
class OpenApiConfigTest {

  private final OpenApiConfig config = new OpenApiConfig();

  @Test
  void shouldBuildOpenApiWithSecuritySchemesAndGdalMapnikDocs() {
    OpenAPI openApi =
        config.gisConsoleOpenApi(
            8081, "", "http://127.0.0.1:9090/readyz", "http://127.0.0.1:8082/readyz");

    assertThat(openApi.getInfo()).isNotNull();
    assertThat(openApi.getInfo().getTitle()).isNotBlank();
    assertThat(openApi.getInfo().getDescription())
        .contains("gis-processor")
        .contains("build_geology_model")
        .contains("ingest_vector")
        .contains("gis-map-server")
        .contains("/tiles/")
        .contains("/ogc/wfs")
        .contains("/geology/");

    assertThat(openApi.getComponents()).isNotNull();
    assertThat(openApi.getComponents().getSecuritySchemes())
        .containsKeys(OpenApiConfig.SECURITY_SCHEME_BEARER, OpenApiConfig.SECURITY_SCHEME_API_KEY);
    assertThat(openApi.getServers())
        .extracting(Server::getUrl)
        .contains("http://127.0.0.1:8081", "http://127.0.0.1:8082");
  }

  @Test
  void shouldCustomizeExternalMapnikAndGdalPaths() {
    OpenAPI openApi =
        config.gisConsoleOpenApi(
            8081, "", "http://127.0.0.1:9090/readyz", "http://127.0.0.1:8082/readyz");
    OpenApiCustomizer customizer =
        config.externalServicesOpenApiCustomizer(
            "", "http://127.0.0.1:9090/readyz", "http://127.0.0.1:8082/readyz");

    customizer.customise(openApi);

    assertThat(openApi.getPaths())
        .containsKeys(
            "/tiles/{slug}/{z}/{x}/{y}.{ext}",
            "/ogc/wms",
            "/ogc/wfs",
            "/mvt/{slug}/{z}/{x}/{y}.pbf",
            "/terrain/{slug}/layer.json",
            "/3dtiles/{artifactKey}",
            "/models/{artifactKey}",
            "/gravity/{slug}/manifest.json",
            "/geology/{layerId}/manifest.json",
            "/styles/geology-textures/{path}",
            "/readyz",
            "/healthz");

    PathItem tilePath = openApi.getPaths().get("/tiles/{slug}/{z}/{x}/{y}.{ext}");
    assertThat(tilePath.getServers())
        .extracting(Server::getUrl)
        .containsExactly("http://127.0.0.1:8082");

    PathItem gdalHealthPath = openApi.getPaths().get("/healthz");
    assertThat(gdalHealthPath.getServers())
        .extracting(Server::getUrl)
        .containsExactly("http://127.0.0.1:9090");
  }

  @Test
  void shouldPreferConfiguredMapPublicBaseUrl() {
    OpenAPI openApi =
        config.gisConsoleOpenApi(
            8081,
            "https://maps.example.com/",
            "http://10.0.0.5:9090/readyz",
            "http://10.0.0.6:8082/readyz");

    assertThat(openApi.getServers())
        .extracting(Server::getUrl)
        .contains("https://maps.example.com");
    assertThat(openApi.getInfo().getDescription()).contains("http://10.0.0.5:9090");
  }
}
