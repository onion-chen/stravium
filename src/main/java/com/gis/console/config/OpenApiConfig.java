package com.gis.console.config;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.Operation;
import io.swagger.v3.oas.models.PathItem;
import io.swagger.v3.oas.models.Paths;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.media.StringSchema;
import io.swagger.v3.oas.models.parameters.Parameter;
import io.swagger.v3.oas.models.responses.ApiResponse;
import io.swagger.v3.oas.models.responses.ApiResponses;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import io.swagger.v3.oas.models.tags.Tag;
import java.net.URI;
import java.util.List;
import org.springdoc.core.customizers.OpenApiCustomizer;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * OpenAPI / Scalar 接口文档配置。
 *
 * <p>统一维护平台控制面（{@code gis-console-server}）的鉴权方案、服务地址，并在文档说明与交互路径中补充 GDAL 计算面（{@code
 * gis-processor}）与 Mapnik 出图分发面（{@code gis-map-server}）的调用用法与在线调试入口。
 */
@Configuration
public class OpenApiConfig {

  public static final String SECURITY_SCHEME_BEARER = "bearerAuth";
  public static final String SECURITY_SCHEME_API_KEY = "apiKeyAuth";
  public static final String TAG_MAPNIK = "Mapnik 出图与分发 (gis-map-server)";
  public static final String TAG_GDAL = "GDAL 计算探针 (gis-processor)";

  private static final String DEFAULT_CONTROL_BASE_URL = "http://127.0.0.1:8081";
  private static final String DEFAULT_MAPNIK_BASE_URL = "http://127.0.0.1:8082";
  private static final String DEFAULT_GDAL_BASE_URL = "http://127.0.0.1:9090";

  /** 构建平台 OpenAPI 主元数据、鉴权方案与 GDAL / Mapnik 调用指南。 */
  @Bean
  public OpenAPI gisConsoleOpenApi(
      @Value("${server.port:8081}") int serverPort,
      @Value("${app.map.public-base-url:}") String mapPublicBaseUrl,
      @Value("${app.services.gdal-health-url:http://127.0.0.1:9090/readyz}") String gdalHealthUrl,
      @Value("${app.services.mapnik-health-url:http://127.0.0.1:8082/readyz}")
          String mapnikHealthUrl) {
    String controlBaseUrl =
        serverPort > 0 ? "http://127.0.0.1:" + serverPort : DEFAULT_CONTROL_BASE_URL;
    String mapnikBaseUrl = resolveMapnikBaseUrl(mapPublicBaseUrl, mapnikHealthUrl);
    String gdalBaseUrl = extractOrigin(gdalHealthUrl, DEFAULT_GDAL_BASE_URL);

    return new OpenAPI()
        .info(
            new Info()
                .title("GIS Console Platform API")
                .version("v1")
                .description(buildDescription(controlBaseUrl, mapnikBaseUrl, gdalBaseUrl)))
        .servers(
            List.of(
                new Server().url(controlBaseUrl).description("控制面 API（gis-console-server）"),
                new Server().url(mapnikBaseUrl).description("Mapnik 出图与 3D/地形分发面（gis-map-server）")))
        .components(
            new Components()
                .addSecuritySchemes(
                    SECURITY_SCHEME_BEARER,
                    new SecurityScheme()
                        .type(SecurityScheme.Type.HTTP)
                        .scheme("bearer")
                        .bearerFormat("JWT")
                        .description("管理端接口认证：Authorization: Bearer <jwt>"))
                .addSecuritySchemes(
                    SECURITY_SCHEME_API_KEY,
                    new SecurityScheme()
                        .type(SecurityScheme.Type.APIKEY)
                        .in(SecurityScheme.In.HEADER)
                        .name("X-API-Key")
                        .description("开放目录与私有图层访问密钥：X-API-Key: <api-key>")));
  }

  /** 向 OpenAPI 文档追加 Mapnik 出图面与 GDAL 计算探针的外部服务端点，供 Scalar 在线调试。 */
  @Bean
  public OpenApiCustomizer externalServicesOpenApiCustomizer(
      @Value("${app.map.public-base-url:}") String mapPublicBaseUrl,
      @Value("${app.services.gdal-health-url:http://127.0.0.1:9090/readyz}") String gdalHealthUrl,
      @Value("${app.services.mapnik-health-url:http://127.0.0.1:8082/readyz}")
          String mapnikHealthUrl) {
    String mapnikBaseUrl = resolveMapnikBaseUrl(mapPublicBaseUrl, mapnikHealthUrl);
    String gdalBaseUrl = extractOrigin(gdalHealthUrl, DEFAULT_GDAL_BASE_URL);

    return openApi -> {
      openApi.addTagsItem(
          new Tag()
              .name(TAG_MAPNIK)
              .description(
                  "无状态只读出图与空间资源分发服务（"
                      + mapnikBaseUrl
                      + "）。支持 XYZ/WMS 1.3.0/1.1.1、只读 WFS、MVT、地形、3D Tiles、Three.js 单体模型、重力场与地质模型；私有图层经网关 auth_request 鉴权后透传。"));
      openApi.addTagsItem(
          new Tag()
              .name(TAG_GDAL)
              .description(
                  "GDAL 异步计算与数据入库 Worker（"
                      + gdalBaseUrl
                      + "，无公网业务端口）。所有空间计算算子均通过控制面 POST /api/v1/admin/jobs 异步提交，此处仅提供内部探针端点调试（含 /healthz、/readyz、/metrics）。"));

      Paths paths = openApi.getPaths();
      if (paths == null) {
        paths = new Paths();
        openApi.setPaths(paths);
      }

      Server mapnikServer =
          new Server().url(mapnikBaseUrl).description("Mapnik 出图与分发面（gis-map-server）");
      Server gdalServer = new Server().url(gdalBaseUrl).description("GDAL 计算面探针（gis-processor）");

      registerMapnikPaths(paths, mapnikServer);
      registerGdalPaths(paths, gdalServer);
    };
  }

  private void registerMapnikPaths(Paths paths, Server mapnikServer) {
    paths.addPathItem(
        "/tiles/{slug}/{z}/{x}/{y}.{ext}",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取 XYZ 栅格瓦片（Mapnik 渲染 / 预切片直出）",
            "vector 或非预切片 imagery 图层由 Mapnik 实时渲染（仅支持 .png，含 @2x）；预切片 imagery 图层直接流式返回静态瓦片（png / webp / jpg）。",
            List.of(
                pathParam("slug", "图层唯一标识 slug", "demo-vector"),
                pathParam("z", "缩放级别（0–22）", "10"),
                pathParam("x", "瓦片列号", "843"),
                pathParam("y", "瓦片行号（XYZ）", "388"),
                pathParam("ext", "图片扩展名（png / webp / jpg）", "png"),
                queryParam("v", "图层样式版本（styleVersion），匹配时返回 immutable 强缓存", "1")),
            "image/png | image/webp | image/jpeg 瓦片流"));

    paths.addPathItem(
        "/ogc/wms",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "OGC WMS 出图服务（1.3.0 / 1.1.1）",
            "支持 GetCapabilities 与 GetMap，由 Mapnik 按图层样式实时出图。",
            List.of(
                queryParam("service", "固定为 WMS", "WMS"),
                queryParam("version", "WMS 版本（1.3.0 / 1.1.1）", "1.3.0"),
                queryParam("request", "请求类型（GetMap / GetCapabilities）", "GetMap"),
                queryParam("layers", "图层 slug", "demo-vector"),
                queryParam("bbox", "范围（minx,miny,maxx,maxy）", "116.2,39.8,116.6,40.1"),
                queryParam("width", "图片宽度（px）", "512"),
                queryParam("height", "图片高度（px）", "512"),
                queryParam("crs", "WMS 1.3.0 坐标系（1.1.1 使用 srs）", "EPSG:3857"),
                queryParam("format", "输出格式", "image/png")),
            "WMS 影像或 Capabilities XML"));

    paths.addPathItem(
        "/ogc/wfs",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "OGC WFS 只读要素服务（2.0.0 / 1.1.0）",
            "只读查询 PostGIS 矢量表，支持 GetCapabilities / DescribeFeatureType / GetFeature。",
            List.of(
                queryParam("service", "固定为 WFS", "WFS"),
                queryParam("version", "WFS 版本（2.0.0 / 1.1.0）", "2.0.0"),
                queryParam("request", "请求类型（GetFeature / GetCapabilities）", "GetFeature"),
                queryParam("typenames", "图层 slug", "demo-vector"),
                queryParam("outputFormat", "输出格式（如 application/json）", "application/json"),
                queryParam("count", "最大返回要素数", "100")),
            "GeoJSON / GML 要素集合"));

    paths.addPathItem(
        "/mvt/{slug}/{z}/{x}/{y}.pbf",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取 MVT 矢量瓦片（ST_AsMVT）",
            "从只读 PostGIS 实时生成 Mapbox Vector Tile（.pbf），适用于 OpenLayers 等前端矢量渲染。",
            List.of(
                pathParam("slug", "矢量图层 slug", "demo-vector"),
                pathParam("z", "缩放级别", "12"),
                pathParam("x", "瓦片列号", "3374"),
                pathParam("y", "瓦片行号", "1553"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "application/vnd.mapbox-vector-tile 二进制流"));

    paths.addPathItem(
        "/terrain/{slug}/layer.json",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取 Cesium 地形元数据（layer.json）",
            "支持 Quantized-Mesh（.terrain）与 Terrain-RGB（.png/.webp）地形切片入口。",
            List.of(
                pathParam("slug", "地形图层 slug", "demo-terrain"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "地形 layer.json 描述文档"));

    paths.addPathItem(
        "/3dtiles/{artifactKey}",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取 3D Tiles 入口与切片",
            "透传分发 gis-models 桶中的 tileset.json 及同级 .b3dm/.glb 切片文件。",
            List.of(
                pathParam(
                    "artifactKey", "对象相对路径（如 models/12/tileset.json）", "models/12/tileset.json"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "3D Tiles JSON 或切片二进制流"));

    paths.addPathItem(
        "/models/{artifactKey}",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取 Three.js 单体三维模型",
            "透传分发 gis-models 桶中的 glb / gltf / obj 等单体模型资源。",
            List.of(
                pathParam("artifactKey", "对象相对路径（如 three/15/model.glb）", "three/15/model.glb"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "三维模型二进制流"));

    paths.addPathItem(
        "/gravity/{slug}/manifest.json",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取重力场数据清单",
            "读取 gravity/{datasetId}/manifest.json，配合 frames/XXXX.f32 在 Cesium 中渲染时序场数据。",
            List.of(
                pathParam("slug", "重力场图层 slug", "demo-gravity"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "重力场 manifest.json"));

    paths.addPathItem(
        "/geology/{layerId}/manifest.json",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取钻孔三维地质模型清单",
            "注意路径参数为数字图层 ID（非 slug）。同目录下还包含 boreholes.json、model.glb、strata/*.glb 与 surfaces.bin。",
            List.of(
                pathParam("layerId", "正整数图层 ID（gis_layers.id）", "1"),
                queryParam("v", "图层样式版本（styleVersion）", "1")),
            "地质模型 manifest.json"));

    paths.addPathItem(
        "/styles/geology-textures/{path}",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "获取地质贴图静态资源",
            "仅允许 png / webp / jpg / jpeg / svg 扩展名，统一返回短缓存与 ETag。",
            List.of(
                pathParam("path", "贴图相对路径", "sandstone.png"), queryParam("v", "可选版本缓存分隔参数", "1")),
            "贴图二进制流"));

    paths.addPathItem(
        "/readyz",
        externalGet(
            mapnikServer,
            TAG_MAPNIK,
            "Mapnik 就绪探针",
            "检查 gis-map-server 与只读数据库/对象存储连通状态。",
            List.of(),
            "200 OK 表示出图服务就绪"));
  }

  private void registerGdalPaths(Paths paths, Server gdalServer) {
    paths.addPathItem(
        "/healthz",
        externalGet(
            gdalServer,
            TAG_GDAL,
            "GDAL Worker 存活探针",
            "仅内部访问。Worker 另提供 /readyz（就绪探针，检查队列与存储）与 /metrics（Prometheus 指标）。所有 GDAL 空间计算任务请通过控制面 POST /api/v1/admin/jobs 提交。",
            List.of(),
            "200 OK 表示计算 Worker 进程存活"));
  }

  private static PathItem externalGet(
      Server server,
      String tag,
      String summary,
      String description,
      List<Parameter> parameters,
      String okDescription) {
    Operation operation =
        new Operation()
            .addTagsItem(tag)
            .summary(summary)
            .description(description)
            .responses(
                new ApiResponses()
                    .addApiResponse("200", new ApiResponse().description(okDescription)));
    if (parameters != null && !parameters.isEmpty()) {
      operation.setParameters(parameters);
    }
    return new PathItem().servers(List.of(server)).get(operation);
  }

  private static Parameter pathParam(String name, String description, String example) {
    return new Parameter()
        .name(name)
        .in("path")
        .required(true)
        .description(description)
        .example(example)
        .schema(new StringSchema());
  }

  private static Parameter queryParam(String name, String description, String example) {
    return new Parameter()
        .name(name)
        .in("query")
        .required(false)
        .description(description)
        .example(example)
        .schema(new StringSchema());
  }

  private static String resolveMapnikBaseUrl(String mapPublicBaseUrl, String mapnikHealthUrl) {
    if (mapPublicBaseUrl != null && !mapPublicBaseUrl.isBlank()) {
      return stripTrailingSlash(mapPublicBaseUrl.trim());
    }
    return extractOrigin(mapnikHealthUrl, DEFAULT_MAPNIK_BASE_URL);
  }

  private static String extractOrigin(String url, String fallback) {
    if (url == null || url.isBlank()) {
      return fallback;
    }
    try {
      URI uri = URI.create(url.trim());
      if (uri.getScheme() == null || uri.getHost() == null) {
        return fallback;
      }
      int port = uri.getPort();
      return port > 0
          ? uri.getScheme() + "://" + uri.getHost() + ":" + port
          : uri.getScheme() + "://" + uri.getHost();
    } catch (IllegalArgumentException ex) {
      return fallback;
    }
  }

  private static String stripTrailingSlash(String value) {
    int end = value.length();
    while (end > 0 && value.charAt(end - 1) == '/') {
      end--;
    }
    return end == 0 ? value : value.substring(0, end);
  }

  private static String buildDescription(
      String controlBaseUrl, String mapnikBaseUrl, String gdalBaseUrl) {
    return """
    地理信息管理平台控制面 API 文档（Scalar），同时汇总 **GDAL 计算面（`gis-processor`）** 与 **Mapnik 出图及空间分发面（`gis-map-server`）** 的完整调用用法。

    ---

    ## 1. 三服务架构与认证

    | 服务 | 默认地址 | 职责 |
    |---|---|---|
    | `gis-console-server` | `%s` | 控制面：认证、API Key、空间资产目录、异步任务编排、样式版本与服务目录 |
    | `gis-map-server` | `%s` | 出图与分发面：无状态只读 XYZ/WMS/WFS/MVT/Terrain/3D Tiles/模型/重力场/地质模型分发 |
    | `gis-processor` | `%s` | 计算面：GDAL 异步空间计算与数据入库 Worker（无公网业务端口，仅内部探针） |

    - **管理端认证（Bearer JWT）**：先调用 `POST /api/v1/auth/challenge` 与 `POST /api/v1/auth/login` 获取 JWT，点击右上角 **Authentication → bearerAuth** 填入令牌即可调试所有 `/api/v1/admin/**` 接口。
    - **服务目录与私有图层（API Key）**：在请求头携带 `X-API-Key: <key>` 调用 `GET /api/v1/open/catalog` 或 `GET /api/v1/open/layers`，并在访问私有出图服务时由网关透传鉴权。

    ---

    ## 2. GDAL 计算面（`gis-processor`）调用用法

    `gis-processor` 不暴露公网业务接口，所有 GDAL / 三维 / 地质计算均通过控制面异步任务接口编排执行：

    1. 上传或登记数据集：`POST /api/v1/admin/datasets/upload`（或 `POST /api/v1/admin/datasets`）
    2. 提交异步任务：`POST /api/v1/admin/jobs`（传 `datasetId`、`jobType`、`params`）
    3. 轮询任务状态：`GET /api/v1/admin/jobs/{id}`（观察 `status` 与 `progress`，状态为 `pending` / `running` / `succeeded` / `failed` / `canceled`）
    4. 异常处理：`POST /api/v1/admin/jobs/{id}/retry` 重试失败/已取消任务；`POST /api/v1/admin/jobs/{id}/cancel` 取消执行中任务

    ### 支持的 18 种算子清单

    | `jobType` | 队列 | 模式 | 适用类别 / 关键 `params` 参数说明 |
    |---|---|---|---|
    | `probe` | `light` | 直写源数据集 | 轻量元数据探测，参数可为空 |
    | `ingest_vector` | `heavy` | 直写源数据集 | 矢量文件入库至 `gis_data.layer_{datasetId}`（EPSG:4326） |
    | `build_cog` | `heavy` | 直写源数据集 | 栅格转 Cloud Optimized GeoTIFF（`cog/{id}.tif`） |
    | `build_imagery_tiles` | `heavy` | 派生新数据集 | `imagery` 栅格切片：`minZoom`(0..22)、`maxZoom`(0..22)、`format`(`png`/`webp`/`jpg`)、`tileSize`(256)、`resampling`(`bilinear`) |
    | `ingest_imagery_tiles` | `heavy` | 直写源数据集 | `imagery` 预切片 ZIP 入库（自动校验 TMS/XYZ 并归一化为 XYZ） |
    | `build_terrain` | `heavy` | 直写源数据集 | DEM 生成地形瓦片（`terrain/{id}/layer.json`） |
    | `ingest_terrain_tiles` | `heavy` | 直写源数据集 | `terrain` 预切片 ZIP 入库（Quantized-Mesh `.terrain` 或 Terrain-RGB `.png`/`.webp`） |
    | `package_3dtiles` | `heavy` | 直写源数据集 | 打包 3D Tiles 产物 |
    | `extrude_3dtiles` | `heavy` | 派生新数据集 | `vector` 白模拉伸为 3D Tiles：`heightField`(必填)、`baseHeightField`、`heightScale`(1.0)、`defaultHeight`(10.0)、`color`(`#E2E8F0`) |
    | `convert_model_3d` | `heavy` | 派生新数据集 | `model_3d` 格式转换：`targetFormat`(`glb`/`gltf`/`obj`/`3dtiles`)、`upAxis`(`Y`/`Z`)、`draco`(false)、`scale`(1.0) |
    | `ingest_three_model` | `heavy` | 直写源数据集 | Three.js 单体模型入库 |
    | `ingest_gravity_field` | `heavy` | 直写源数据集 | 重力场时序数据入库（`manifest.json` + `frames/XXXX.f32`） |
    | `build_geology_model` | `heavy` | 直写源数据集 | 钻孔三维地质建模：`srid`(必填)、`interpolation`(`kriging`/`rbf`/`idw`)、`gridSize`(10..500，默认 100)、`bufferRatio`(0..1，默认 0.1)、`schemeId`(可选) |
    | `reproject` | `heavy` | 派生新数据集 | `vector`/`imagery` 重投影：`targetSrid`(默认 4490 CGCS2000) |
    | `simplify` | `heavy` | 派生新数据集 | `vector` 抽稀简化：`tolerance`(>0，默认 0.0001)、`preserveTopology`(true) |
    | `contour` | `heavy` | 派生新数据集 | `terrain` 等高线提取：`interval`(>0，默认 50.0)、`elevationField`(`elevation`) |
    | `clip` | `heavy` | 直写源数据集 | 矢量/栅格裁剪 |
    | `buffer` | `heavy` | 直写源数据集 | 矢量缓冲区分析 |

    ### 常用 GDAL 任务提交示例

    ```bash
    # 1. 矢量入库（ingest_vector）
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" \\
      -H "Content-Type: application/json" \\
      -d '{"datasetId": 10, "jobType": "ingest_vector", "params": {}}'

    # 2. 影像瓦片切片（build_imagery_tiles，派生新数据集）
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" \\
      -H "Content-Type: application/json" \\
      -d '{"datasetId": 12, "jobType": "build_imagery_tiles", "params": {"minZoom": 0, "maxZoom": 14, "format": "webp", "tileSize": 256, "resampling": "bilinear"}}'

    # 3. 矢量白模生成 3D Tiles（extrude_3dtiles，派生新数据集）
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" \\
      -H "Content-Type: application/json" \\
      -d '{"datasetId": 10, "jobType": "extrude_3dtiles", "params": {"heightField": "height", "heightScale": 1.0, "defaultHeight": 12.0, "color": "#E2E8F0"}}'

    # 4. 三维模型格式转换（convert_model_3d，派生新数据集）
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" \\
      -H "Content-Type: application/json" \\
      -d '{"datasetId": 15, "jobType": "convert_model_3d", "params": {"targetFormat": "glb", "upAxis": "Y", "draco": true, "scale": 1.0}}'

    # 5. 钻孔三维地质建模（build_geology_model）
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" \\
      -H "Content-Type: application/json" \\
      -d '{"datasetId": 20, "jobType": "build_geology_model", "params": {"srid": 4547, "interpolation": "kriging", "gridSize": 100, "bufferRatio": 0.1}}'

    # 6. 重投影 / 抽稀 / 等高线
    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" -H "Content-Type: application/json" \\
      -d '{"datasetId": 10, "jobType": "reproject", "params": {"targetSrid": 4490}}'

    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" -H "Content-Type: application/json" \\
      -d '{"datasetId": 10, "jobType": "simplify", "params": {"tolerance": 0.0002, "preserveTopology": true}}'

    curl -X POST "%s/api/v1/admin/jobs" \\
      -H "Authorization: Bearer <JWT>" -H "Content-Type: application/json" \\
      -d '{"datasetId": 18, "jobType": "contour", "params": {"interval": 50.0, "elevationField": "elevation"}}'
    ```

    ### 计算面内部探针（仅内网）

    - 存活探针：`GET %s/healthz`
    - 就绪探针：`GET %s/readyz`
    - 监控指标：`GET %s/metrics`

    ---

    ## 3. Mapnik 出图与空间分发面（`gis-map-server`）调用用法

    推荐调用流程：先请求 `GET /api/v1/open/catalog`（或 `GET /api/v1/open/layers`）获取已发布服务清单与当前 `styleVersion`，再按以下 URL 模板请求出图面：

    ### 服务类型与 URL 模板

    | `serviceType` | 支持版本 | URL 模板 | 说明 |
    |---|---|---|---|
    | `wms_wmts` | `1.3.0` / `1.1.1` | `%s/tiles/{slug}/{z}/{x}/{y}.{ext}?v={styleVersion}` | Mapnik 实时渲染（`.png`，支持 `@2x`）或预切片直出（`png`/`webp`/`jpg`）；WMS 入口：`/ogc/wms` |
    | `wfs` | `2.0.0` / `1.1.0` | `%s/ogc/wfs?service=WFS&version={serviceVersion}&typenames={slug}` | 只读 PostGIS 矢量要素查询 |
    | `mvt` | `1.0` | `%s/mvt/{slug}/{z}/{x}/{y}.pbf?v={styleVersion}` | 只读 PostGIS `ST_AsMVT` 矢量瓦片 |
    | `terrain` | `1.0.0` | `%s/terrain/{slug}/layer.json?v={styleVersion}` | Cesium Quantized-Mesh / Terrain-RGB 地形 |
    | `3dtiles` | `1.0` / `1.1` | `%s/3dtiles/{artifactKey}?v={styleVersion}` | 3D Tiles `tileset.json` 及切片 |
    | `three_model` | `1.0` | `%s/models/{artifactKey}?v={styleVersion}` | Three.js 单体模型（glb/gltf/obj） |
    | `gravity_field` | `1.0` | `%s/gravity/{slug}/manifest.json?v={styleVersion}` | 重力场清单与时序帧 |
    | `geology_model` | `1.0` | `%s/geology/{layerId}/manifest.json?v={styleVersion}` | 钻孔三维地质模型（路径用数字 `layerId`） |
    | 地质贴图 | — | `%s/styles/geology-textures/{path}?v={styleVersion}` | 支持 `png`/`webp`/`jpg`/`jpeg`/`svg` |

    ### 缓存与鉴权语义

    - **版本缓存**：查询参数 `?v={styleVersion}` 与数据库当前版本一致时返回强缓存（`immutable`）；图层或样式更新后控制面原子递增 `style_version`，旧缓存自然失效。
    - **协商缓存**：支持透传 `ETag` 与 `If-None-Match` → `304 Not Modified`。
    - **高清瓦片**：Mapnik 渲染分支支持 `@2x`（如 `/tiles/{slug}/{z}/{x}/{y}@2x.png`）；预切片直出分支不支持 `@2x`（返回 `400`）。
    - **私有图层鉴权**：生产环境由网关通过 `auth_request` 调用控制面 `GET /internal/auth/check-layer`：
      - 支持 `Authorization: Bearer <jwt>` 或 `X-API-Key: <key>`
      - 无效/过期/已吊销 API Key → `401`；有效但未授权私有图层或跨租户 → `403`；公开图层匿名放行 → `200`

    ### 客户端调用示例

    ```bash
    # 1. 拉取 XYZ 栅格瓦片（携带版本与 API Key）
    curl -H "X-API-Key: <API_KEY>" \\
      "%s/tiles/demo-vector/10/843/388.png?v=1" -o tile.png

    # 2. 查询只读 WFS 要素
    curl "%s/ogc/wfs?service=WFS&version=2.0.0&request=GetFeature&typenames=demo-vector&outputFormat=application/json&count=20"

    # 3. 获取地质模型清单（使用数字 layerId）
    curl "%s/geology/1/manifest.json?v=1"
    ```

    ```js
    // OpenLayers 加载 XYZ 瓦片
    import TileLayer from 'ol/layer/Tile';
    import XYZ from 'ol/source/XYZ';

    const layer = new TileLayer({
      source: new XYZ({
        url: '%s/tiles/demo-vector/{z}/{x}/{y}.png?v=1',
      }),
    });

    // Cesium 加载地形与 3D Tiles
    const terrainProvider = await Cesium.CesiumTerrainProvider.fromUrl(
      '%s/terrain/demo-terrain?v=1'
    );
    const tileset = await Cesium.Cesium3DTileset.fromUrl(
      '%s/3dtiles/models/12/tileset.json?v=1'
    );
    ```
    """
        .formatted(
            controlBaseUrl,
            mapnikBaseUrl,
            gdalBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            controlBaseUrl,
            gdalBaseUrl,
            gdalBaseUrl,
            gdalBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl,
            mapnikBaseUrl);
  }
}
