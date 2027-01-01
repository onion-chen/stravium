package com.gis.console.config;

import static org.assertj.core.api.Assertions.assertThat;

import com.gis.console.controller.admin.ApiKeyController;
import com.gis.console.controller.admin.CrsController;
import com.gis.console.controller.admin.DatasetController;
import com.gis.console.controller.admin.FolderController;
import com.gis.console.controller.admin.GeologyController;
import com.gis.console.controller.admin.GeologySchemeController;
import com.gis.console.controller.admin.GeologyTextureController;
import com.gis.console.controller.admin.JobController;
import com.gis.console.controller.admin.LayerController;
import com.gis.console.controller.admin.OverviewController;
import com.gis.console.controller.admin.StyleTemplateController;
import com.gis.console.controller.admin.ToolboxController;
import com.gis.console.controller.auth.AuthController;
import com.gis.console.controller.internal.InternalLayerAuthController;
import com.gis.console.controller.open.OpenCatalogController;
import com.gis.console.controller.open.PingController;
import com.gis.console.controller.open.PublicLayerController;
import com.gis.console.entity.auth.dto.LoginChallengeRequest;
import com.gis.console.entity.auth.dto.LoginRequest;
import com.gis.console.entity.gis.dto.GeologyValidateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.dto.GisGeologySchemeRule;
import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.dto.GisGeologyStyleConfig;
import com.gis.console.entity.gis.dto.GisGeologyTextureUpdateRequest;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.dto.GisStyleTemplateSaveRequest;
import com.gis.console.entity.gis.dto.ToolboxInspectCrsRequest;
import com.gis.console.entity.gis.dto.ToolboxJobCreateRequest;
import com.gis.console.entity.gis.dto.ToolboxMkdirRequest;
import com.gis.console.entity.gis.dto.ToolboxSettingUpdateRequest;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.PathItem;
import io.swagger.v3.oas.models.servers.Server;
import java.lang.reflect.Method;
import java.lang.reflect.Parameter;
import java.lang.reflect.RecordComponent;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springdoc.core.customizers.OpenApiCustomizer;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;

/** {@link OpenApiConfig} 单元测试。 */
class OpenApiConfigTest {

  private final OpenApiConfig config = new OpenApiConfig();

  @Test
  void shouldBuildOpenApiWithSecuritySchemesAndGdalMapnikDocs() {
    OpenAPI openApi =
        config.gisConsoleOpenApi(
            8081, "", "http://127.0.0.1:9090/readyz", "http://127.0.0.1:8082/readyz");

    assertThat(openApi.getInfo()).isNotNull();
    assertThat(openApi.getInfo().getTitle()).isEqualTo("Stravium Platform API");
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

  @Test
  void shouldHaveChineseDescriptionOnAllControllerRequestParameters() {
    List<Class<?>> controllers =
        List.of(
            ApiKeyController.class,
            CrsController.class,
            DatasetController.class,
            FolderController.class,
            GeologyController.class,
            GeologySchemeController.class,
            GeologyTextureController.class,
            JobController.class,
            LayerController.class,
            OverviewController.class,
            StyleTemplateController.class,
            ToolboxController.class,
            AuthController.class,
            InternalLayerAuthController.class,
            OpenCatalogController.class,
            PingController.class,
            PublicLayerController.class);

    List<String> missing = new ArrayList<>();
    for (Class<?> controller : controllers) {
      for (Method method : controller.getDeclaredMethods()) {
        for (Parameter param : method.getParameters()) {
          boolean isRequestParam =
              param.isAnnotationPresent(RequestParam.class)
                  || param.isAnnotationPresent(PathVariable.class)
                  || param.isAnnotationPresent(RequestHeader.class);
          if (!isRequestParam) {
            continue;
          }
          io.swagger.v3.oas.annotations.Parameter apiParam =
              param.getAnnotation(io.swagger.v3.oas.annotations.Parameter.class);
          if (apiParam == null || apiParam.description().isBlank()) {
            missing.add(
                controller.getSimpleName() + "#" + method.getName() + "(" + param.getName() + ")");
          }
        }
      }
    }

    assertThat(missing).as("缺少 @Parameter(description = ...) 的控制器参数").isEmpty();
  }

  @Test
  void shouldHaveChineseSchemaDescriptionOnAllRequestDtos() {
    List<Class<?>> dtos =
        List.of(
            LoginChallengeRequest.class,
            LoginRequest.class,
            GeologyValidateRequest.class,
            GisApiKeyCreateRequest.class,
            GisApiKeyUpdateRequest.class,
            GisBatchMoveFolderRequest.class,
            GisDatasetCreateRequest.class,
            GisDatasetUpdateRequest.class,
            GisFolderCreateRequest.class,
            GisFolderUpdateRequest.class,
            GisGeologySchemeRule.class,
            GisGeologySchemeSaveRequest.class,
            GisGeologyStyleConfig.class,
            GisGeologyStyleConfig.LayerOverride.class,
            GisGeologyTextureUpdateRequest.class,
            GisJobCreateRequest.class,
            GisLayerSaveRequest.class,
            GisPresignUploadRequest.class,
            GisStyleConfig.class,
            GisStyleConfig.PointStyle.class,
            GisStyleConfig.LineStyle.class,
            GisStyleConfig.PolygonStyle.class,
            GisStyleConfig.LabelStyle.class,
            GisStyleConfig.CategorizedStyle.class,
            GisStyleConfig.CategoryItem.class,
            GisStyleConfig.GraduatedStyle.class,
            GisStyleConfig.GraduatedBreak.class,
            GisStyleConfig.RuleBasedStyle.class,
            GisStyleConfig.StyleRule.class,
            GisStyleConfig.SymbolOverride.class,
            GisStyleConfig.RasterStyle.class,
            GisStyleConfig.RasterColorizer.class,
            GisStyleConfig.ColorStop.class,
            GisStyleTemplateSaveRequest.class,
            ToolboxInspectCrsRequest.class,
            ToolboxJobCreateRequest.class,
            ToolboxMkdirRequest.class,
            ToolboxSettingUpdateRequest.class);

    List<String> missing = new ArrayList<>();
    for (Class<?> dto : dtos) {
      Schema typeSchema = dto.getAnnotation(Schema.class);
      if (typeSchema == null || typeSchema.description().isBlank()) {
        missing.add(dto.getSimpleName() + " (class)");
      }
      for (RecordComponent component : dto.getRecordComponents()) {
        Schema fieldSchema = component.getAnnotation(Schema.class);
        if (fieldSchema == null) {
          try {
            fieldSchema = dto.getDeclaredField(component.getName()).getAnnotation(Schema.class);
          } catch (NoSuchFieldException ignored) {
            // fallback to accessor below
          }
        }
        if (fieldSchema == null && component.getAccessor() != null) {
          fieldSchema = component.getAccessor().getAnnotation(Schema.class);
        }
        if (fieldSchema == null || fieldSchema.description().isBlank()) {
          missing.add(dto.getSimpleName() + "." + component.getName());
        }
      }
    }

    assertThat(missing).as("缺少 @Schema(description = ...) 的请求 DTO 或字段").isEmpty();
  }
}
