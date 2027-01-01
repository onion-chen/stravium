package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.SqlLikeUtils;
import com.gis.console.common.page.PageQuery;
import com.gis.console.common.page.PageUtils;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.GisGeologyScheme;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisGeologyStyleConfig;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.dto.GisStyleConfig;
import com.gis.console.entity.gis.dto.GisWhiteModelStyleConfig;
import com.gis.console.entity.gis.vo.GisCatalogFolderNodeView;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
import com.gis.console.entity.gis.vo.GisLayerLegendView;
import com.gis.console.entity.gis.vo.GisLayerLegendView.LegendItem;
import com.gis.console.entity.gis.vo.GisLayerPreviewView;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.service.gis.GisApiKeyService;
import com.gis.console.service.gis.GisApiKeyService.ResolvedApiKey;
import com.gis.console.service.gis.GisFolderService;
import com.gis.console.service.gis.GisLayerService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** GIS 图层发布与服务目录实现：校验数据集 category 与 serviceType 匹配，维护 Mapnik 样式版本号。 */
@Service
public class GisLayerServiceImpl implements GisLayerService {

  private static final Map<String, List<String>> SUPPORTED_SERVICE_VERSIONS =
      Map.of(
          "wms_wmts", List.of("1.3.0", "1.1.1"),
          "wfs", List.of("2.0.0", "1.1.0"),
          "mvt", List.of("1.0"),
          "terrain", List.of("1.0.0"),
          "3dtiles", List.of("1.0", "1.1"),
          "three_model", List.of("1.0"),
          "gravity_field", List.of("1.0"),
          "geology_model", List.of("1.0"));

  private static final Map<String, List<String>> SUPPORTED_ENGINES =
      Map.of(
          "wms_wmts", List.of("openlayers", "cesium"),
          "wfs", List.of("openlayers", "cesium"),
          "mvt", List.of("openlayers"),
          "terrain", List.of("cesium"),
          "3dtiles", List.of("cesium"),
          "gravity_field", List.of("cesium"),
          "three_model", List.of("three"),
          "geology_model", List.of("three", "cesium"));

  private static final String FOLDER_SCOPE = "layer";
  private static final String CATALOG_MODE_TREE = "tree";
  private static final String CATALOG_MODE_FLAT = "flat";
  private static final int DEFAULT_CATALOG_PAGE_SIZE = 20;
  private static final int MAX_CATALOG_PAGE_SIZE = 50;
  private static final int HARD_CATALOG_PAGE_SIZE_CAP = 100;
  private static final Set<String> GEOLOGY_DISPLAY_MODES = Set.of("scheme", "solid");
  private static final Set<String> GEOLOGY_FILL_MODES =
      Set.of("solid", "texture", "tinted_texture");
  private static final Pattern HEX_COLOR_PATTERN =
      Pattern.compile("^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$");
  private static final Set<String> WHITE_MODEL_COLOR_MODES = Set.of("solid", "height_ramp");
  private static final Pattern FIELD_NAME_PATTERN =
      Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");

  private final GisLayerMapper layerMapper;
  private final GisDatasetMapper datasetMapper;
  private final GisGeologySchemeMapper geologySchemeMapper;
  private final GisFolderService folderService;
  private final GisApiKeyService apiKeyService;
  private final MapnikStyleBuilder styleBuilder;
  private final ObjectStorageClient storageClient;
  private final String stylesBucket;
  private final String mapBaseUrl;
  private final ObjectMapper objectMapper;
  private final int defaultCatalogPageSize;
  private final int maxCatalogPageSize;

  public GisLayerServiceImpl(
      GisLayerMapper layerMapper,
      GisDatasetMapper datasetMapper,
      GisGeologySchemeMapper geologySchemeMapper,
      GisFolderService folderService,
      GisApiKeyService apiKeyService,
      MapnikStyleBuilder styleBuilder,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties,
      ObjectMapper objectMapper,
      String mapBaseUrl) {
    this(
        layerMapper,
        datasetMapper,
        geologySchemeMapper,
        folderService,
        apiKeyService,
        styleBuilder,
        storageClient,
        storageProperties,
        objectMapper,
        mapBaseUrl,
        DEFAULT_CATALOG_PAGE_SIZE,
        MAX_CATALOG_PAGE_SIZE);
  }

  @Autowired
  public GisLayerServiceImpl(
      GisLayerMapper layerMapper,
      GisDatasetMapper datasetMapper,
      GisGeologySchemeMapper geologySchemeMapper,
      GisFolderService folderService,
      GisApiKeyService apiKeyService,
      MapnikStyleBuilder styleBuilder,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties,
      ObjectMapper objectMapper,
      @Value("${app.map.public-base-url:}") String mapBaseUrl,
      @Value("${app.catalog.default-page-size:20}") int defaultCatalogPageSize,
      @Value("${app.catalog.max-page-size:50}") int maxCatalogPageSize) {
    this.layerMapper = layerMapper;
    this.datasetMapper = datasetMapper;
    this.geologySchemeMapper = geologySchemeMapper;
    this.folderService = folderService;
    this.apiKeyService = apiKeyService;
    this.styleBuilder = styleBuilder;
    this.storageClient = storageClient;
    this.stylesBucket = storageProperties.getS3().getStylesBucket();
    this.objectMapper = objectMapper;
    this.mapBaseUrl = normalizeBaseUrl(mapBaseUrl);
    int safeMax = Math.max(1, Math.min(maxCatalogPageSize, HARD_CATALOG_PAGE_SIZE_CAP));
    this.maxCatalogPageSize = safeMax;
    this.defaultCatalogPageSize = Math.max(1, Math.min(defaultCatalogPageSize, safeMax));
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisLayerAdminView> list(
      int page,
      int size,
      String serviceType,
      String visibility,
      Boolean enabled,
      Long folderId,
      boolean includeSubfolders) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisLayer> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(
        serviceType != null && !serviceType.isBlank(), GisLayer::getServiceType, serviceType);
    wrapper.eq(visibility != null && !visibility.isBlank(), GisLayer::getVisibility, visibility);
    wrapper.eq(enabled != null, GisLayer::getEnabled, enabled);
    applyFolderFilter(wrapper, folderId, includeSubfolders);
    wrapper.orderByDesc(GisLayer::getUpdatedAt).orderByDesc(GisLayer::getId);
    IPage<GisLayer> result = layerMapper.selectPage(query.toPage(), wrapper);
    Map<Long, String> folderNames = loadFolderNames(result.getRecords());
    return PageUtils.of(
        result, l -> toAdminView(l, resolveFolderName(folderNames, l.getFolderId())));
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisLayerPublicView> listPublicLayers() {
    return listPublicLayers(null, null, true);
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisLayerPublicView> listPublicLayers(
      String apiKey, Long folderId, boolean includeSubfolders) {
    LambdaQueryWrapper<GisLayer> wrapper =
        new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getEnabled, true);
    if (apiKey != null && !apiKey.isBlank()) {
      ResolvedApiKey resolvedKey =
          apiKeyService
              .verify(apiKey)
              .orElseThrow(() -> new BizException(ErrorCode.UNAUTHORIZED, "访问密钥无效或已过期"));
      applyApiKeyPermissionFilter(wrapper, resolvedKey);
    } else {
      wrapper.eq(GisLayer::getVisibility, "public");
    }
    applyFolderFilter(wrapper, folderId, includeSubfolders);
    wrapper.orderByDesc(GisLayer::getId);
    List<GisLayer> layers = layerMapper.selectList(wrapper);
    return toPublicViews(layers);
  }

  @Override
  @Transactional(readOnly = true)
  public GisCatalogResponse getApiKeyCatalog(
      String apiKey,
      String mode,
      int page,
      int size,
      Long folderId,
      boolean includeSubfolders,
      String serviceType,
      String keyword) {
    if (apiKey == null || apiKey.isBlank()) {
      throw new BizException(ErrorCode.UNAUTHORIZED, "请提供有效的访问密钥");
    }
    ResolvedApiKey resolvedKey =
        apiKeyService
            .verify(apiKey)
            .orElseThrow(() -> new BizException(ErrorCode.UNAUTHORIZED, "访问密钥无效或已过期"));

    String normalizedMode = normalizeCatalogMode(mode);
    long safePage = page < 1 ? 1L : page;
    long safeSize = size < 1 ? defaultCatalogPageSize : Math.min(size, maxCatalogPageSize);

    LambdaQueryWrapper<GisLayer> wrapper =
        new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getEnabled, true);
    applyApiKeyPermissionFilter(wrapper, resolvedKey);
    applyFolderFilter(wrapper, folderId, includeSubfolders);
    if (serviceType != null && !serviceType.isBlank()) {
      wrapper.eq(GisLayer::getServiceType, serviceType.trim());
    }
    if (keyword != null && !keyword.isBlank()) {
      String pattern = "%" + SqlLikeUtils.escape(keyword.trim()) + "%";
      wrapper.and(w ->
          w.apply("name ILIKE {0} ESCAPE '\\'", pattern)
              .or()
              .apply("slug ILIKE {0} ESCAPE '\\'", pattern));
    }
    if (CATALOG_MODE_TREE.equals(normalizedMode)) {
      wrapper.orderByAsc(GisLayer::getFolderId).orderByAsc(GisLayer::getId);
    } else {
      wrapper.orderByDesc(GisLayer::getUpdatedAt).orderByDesc(GisLayer::getId);
    }

    IPage<GisLayer> pageResult = layerMapper.selectPage(new Page<>(safePage, safeSize), wrapper);
    long total = pageResult == null ? 0L : pageResult.getTotal();
    List<GisLayer> records = pageResult == null ? List.of() : pageResult.getRecords();
    boolean hasMore = safePage * safeSize < total;
    List<GisLayerPublicView> views = toPublicViews(records);

    if (CATALOG_MODE_FLAT.equals(normalizedMode)) {
      return new GisCatalogResponse(
          CATALOG_MODE_FLAT,
          safePage,
          safeSize,
          maxCatalogPageSize,
          total,
          hasMore,
          views,
          List.of(),
          List.of());
    }

    if (views.isEmpty()) {
      return new GisCatalogResponse(
          CATALOG_MODE_TREE,
          safePage,
          safeSize,
          maxCatalogPageSize,
          total,
          hasMore,
          List.of(),
          List.of(),
          List.of());
    }

    List<GisFolder> allFolders = folderService.listFolders(resolvedKey.tenantId(), FOLDER_SCOPE);
    if (allFolders == null) {
      allFolders = List.of();
    }
    Set<Long> existingFolderIds =
        allFolders.stream()
            .map(GisFolder::getId)
            .filter(Objects::nonNull)
            .collect(Collectors.toSet());

    Map<Long, List<GisLayerPublicView>> servicesByFolder = new HashMap<>();
    List<GisLayerPublicView> uncategorizedServices = new ArrayList<>();
    for (GisLayerPublicView view : views) {
      if (view.folderId() == null || !existingFolderIds.contains(view.folderId())) {
        uncategorizedServices.add(view);
      } else {
        servicesByFolder.computeIfAbsent(view.folderId(), k -> new ArrayList<>()).add(view);
      }
    }

    Map<Long, List<GisFolder>> childrenByParent = new HashMap<>();
    List<GisFolder> roots = new ArrayList<>();
    for (GisFolder folder : allFolders) {
      Long parentId = folder.getParentId();
      if (parentId == null || !existingFolderIds.contains(parentId)) {
        roots.add(folder);
      } else {
        childrenByParent.computeIfAbsent(parentId, k -> new ArrayList<>()).add(folder);
      }
    }

    List<GisCatalogFolderNodeView> tree = new ArrayList<>();
    for (GisFolder root : roots) {
      GisCatalogFolderNodeView node =
          buildPrunedCatalogFolderNode(root, childrenByParent, servicesByFolder);
      if (node != null) {
        tree.add(node);
      }
    }

    return new GisCatalogResponse(
        CATALOG_MODE_TREE,
        safePage,
        safeSize,
        maxCatalogPageSize,
        total,
        hasMore,
        List.of(),
        tree,
        uncategorizedServices);
  }

  private void applyApiKeyPermissionFilter(
      LambdaQueryWrapper<GisLayer> wrapper, ResolvedApiKey resolvedKey) {
    wrapper.eq(GisLayer::getTenantId, resolvedKey.tenantId());
    if (!resolvedKey.allLayers()) {
      Set<Long> expandedFolderIds = apiKeyService.resolveAuthorizedFolderIds(resolvedKey);
      Set<Long> authorizedLayerIds = resolvedKey.layerIds();
      if (authorizedLayerIds.isEmpty() && expandedFolderIds.isEmpty()) {
        wrapper.eq(GisLayer::getVisibility, "public");
      } else {
        wrapper.and(w -> {
          w.eq(GisLayer::getVisibility, "public");
          if (!authorizedLayerIds.isEmpty()) {
            w.or().in(GisLayer::getId, authorizedLayerIds);
          }
          if (!expandedFolderIds.isEmpty()) {
            w.or().in(GisLayer::getFolderId, expandedFolderIds);
          }
        });
      }
    }
  }

  private List<GisLayerPublicView> toPublicViews(List<GisLayer> layers) {
    if (layers == null || layers.isEmpty()) {
      return List.of();
    }
    Set<Long> datasetIds = layers.stream().map(GisLayer::getDatasetId).collect(Collectors.toSet());
    Map<Long, GisDataset> datasetMap =
        datasetMapper.selectByIds(datasetIds).stream()
            .collect(Collectors.toMap(GisDataset::getId, Function.identity()));
    Map<Long, String> folderNames = loadFolderNames(layers);

    return layers.stream()
        .map(layer -> {
          GisDataset dataset = datasetMap.get(layer.getDatasetId());
          int version = layer.getStyleVersion() == null ? 1 : layer.getStyleVersion();
          String serviceUrl = buildServiceUrl(layer, dataset, version);
          return new GisLayerPublicView(
              layer.getId(),
              layer.getSlug(),
              layer.getName(),
              dataset == null ? null : dataset.getCategory(),
              layer.getServiceType(),
              effectiveServiceVersion(layer),
              dataset == null ? null : dataset.getBbox(),
              dataset == null ? null : dataset.getCenterLng(),
              dataset == null ? null : dataset.getCenterLat(),
              dataset == null ? null : dataset.getCenterAlt(),
              version,
              layer.getMinZoom(),
              layer.getMaxZoom(),
              serviceUrl,
              supportedEnginesFor(layer.getServiceType()),
              layer.getFolderId(),
              resolveFolderName(folderNames, layer.getFolderId()));
        })
        .toList();
  }

  private static String normalizeCatalogMode(String mode) {
    if (mode == null || mode.isBlank()) {
      return CATALOG_MODE_TREE;
    }
    String normalized = mode.trim().toLowerCase(Locale.ROOT);
    if (!CATALOG_MODE_TREE.equals(normalized) && !CATALOG_MODE_FLAT.equals(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, "目录模式仅支持 tree 或 flat");
    }
    return normalized;
  }

  private static GisCatalogFolderNodeView buildPrunedCatalogFolderNode(
      GisFolder folder,
      Map<Long, List<GisFolder>> childrenByParent,
      Map<Long, List<GisLayerPublicView>> servicesByFolder) {
    List<GisCatalogFolderNodeView> children = new ArrayList<>();
    for (GisFolder child : childrenByParent.getOrDefault(folder.getId(), List.of())) {
      GisCatalogFolderNodeView childNode =
          buildPrunedCatalogFolderNode(child, childrenByParent, servicesByFolder);
      if (childNode != null) {
        children.add(childNode);
      }
    }
    List<GisLayerPublicView> directServices =
        servicesByFolder.getOrDefault(folder.getId(), List.of());
    if (directServices.isEmpty() && children.isEmpty()) {
      return null;
    }
    return new GisCatalogFolderNodeView(
        folder.getId(),
        folder.getParentId(),
        folder.getName(),
        folder.getPath(),
        folder.getDepth(),
        folder.getSortOrder(),
        directServices,
        children);
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisLayerPreviewView> listPreviewLayers(
      String serviceType, String visibility, Long folderId, boolean includeSubfolders) {
    LambdaQueryWrapper<GisLayer> wrapper =
        new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getEnabled, true);
    wrapper.eq(
        serviceType != null && !serviceType.isBlank(), GisLayer::getServiceType, serviceType);
    wrapper.eq(visibility != null && !visibility.isBlank(), GisLayer::getVisibility, visibility);
    applyFolderFilter(wrapper, folderId, includeSubfolders);
    wrapper.orderByDesc(GisLayer::getUpdatedAt).orderByDesc(GisLayer::getId);
    List<GisLayer> layers = layerMapper.selectList(wrapper);
    if (layers == null || layers.isEmpty()) {
      return List.of();
    }
    Set<Long> datasetIds = layers.stream().map(GisLayer::getDatasetId).collect(Collectors.toSet());
    Map<Long, GisDataset> datasetMap =
        datasetMapper.selectByIds(datasetIds).stream()
            .collect(Collectors.toMap(GisDataset::getId, Function.identity()));
    Map<Long, String> folderNames = loadFolderNames(layers);

    return layers.stream()
        .map(layer -> {
          GisDataset dataset = datasetMap.get(layer.getDatasetId());
          int version = layer.getStyleVersion() == null ? 1 : layer.getStyleVersion();
          String serviceUrl = buildServiceUrl(layer, dataset, version);
          return new GisLayerPreviewView(
              layer.getId(),
              layer.getDatasetId(),
              layer.getSlug(),
              layer.getName(),
              dataset == null ? null : dataset.getCategory(),
              layer.getServiceType(),
              effectiveServiceVersion(layer),
              layer.getVisibility(),
              layer.getEnabled(),
              dataset == null ? null : dataset.getBbox(),
              dataset == null ? null : dataset.getCenterLng(),
              dataset == null ? null : dataset.getCenterLat(),
              dataset == null ? null : dataset.getCenterAlt(),
              version,
              layer.getStyleJson(),
              layer.getMinZoom(),
              layer.getMaxZoom(),
              serviceUrl,
              supportedEnginesFor(layer.getServiceType()),
              layer.getFolderId(),
              resolveFolderName(folderNames, layer.getFolderId()));
        })
        .toList();
  }

  private void applyFolderFilter(
      LambdaQueryWrapper<GisLayer> wrapper, Long folderId, boolean includeSubfolders) {
    if (folderId == null) {
      return;
    }
    if (folderId == 0L) {
      wrapper.isNull(GisLayer::getFolderId);
    } else if (includeSubfolders) {
      List<Long> subtreeIds = folderService.resolveSubtreeFolderIds(folderId, FOLDER_SCOPE);
      wrapper.in(GisLayer::getFolderId, subtreeIds);
    } else {
      Long validFolderId = folderService.validateFolderId(folderId, FOLDER_SCOPE);
      wrapper.eq(GisLayer::getFolderId, validFolderId);
    }
  }

  @Override
  @Transactional(readOnly = true)
  public GisLayerAdminView get(Long id) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    Map<Long, String> folderNames = loadFolderNames(List.of(layer));
    return toAdminView(layer, resolveFolderName(folderNames, layer.getFolderId()));
  }

  @Override
  @Transactional(readOnly = true)
  public GisLayerLegendView getAdminLegend(Long id) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    GisDataset dataset = datasetMapper.selectById(layer.getDatasetId());
    return buildLegendView(layer, dataset);
  }

  @Override
  @Transactional(readOnly = true)
  public GisLayerLegendView getPublicLegend(String slug, String apiKey) {
    if (slug == null || slug.isBlank()) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    GisLayer layer =
        layerMapper.selectOne(
            new LambdaQueryWrapper<GisLayer>()
                .eq(GisLayer::getSlug, slug.trim())
                .eq(GisLayer::getEnabled, true)
                .last("LIMIT 1"));
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    if (apiKey != null && !apiKey.isBlank()) {
      ResolvedApiKey resolvedKey =
          apiKeyService
              .verify(apiKey)
              .orElseThrow(() -> new BizException(ErrorCode.UNAUTHORIZED, "访问密钥无效或已过期"));
      if (!"public".equals(layer.getVisibility())) {
        boolean sameTenant = Objects.equals(layer.getTenantId(), resolvedKey.tenantId());
        boolean allowed =
            sameTenant
                && (resolvedKey.allLayers()
                    || resolvedKey.layerIds().contains(layer.getId())
                    || (layer.getFolderId() != null
                        && apiKeyService
                            .resolveAuthorizedFolderIds(resolvedKey)
                            .contains(layer.getFolderId())));
        if (!allowed) {
          throw new BizException(ErrorCode.FORBIDDEN, "当前访问密钥无权查看该图层图例");
        }
      }
    } else if (!"public".equals(layer.getVisibility())) {
      throw new BizException(ErrorCode.FORBIDDEN, "私有图层需要有效访问密钥");
    }
    GisDataset dataset = datasetMapper.selectById(layer.getDatasetId());
    return buildLegendView(layer, dataset);
  }

  private GisLayerLegendView buildLegendView(GisLayer layer, GisDataset dataset) {
    GisStyleConfig style = parseStyleConfig(layer.getStyleJson());
    String category = dataset == null ? "vector" : dataset.getCategory();
    String geometryHint = "imagery".equals(category) ? "raster" : "polygon";

    if ("imagery".equals(category)) {
      List<LegendItem> items = new ArrayList<>();
      if (style != null
          && style.raster() != null
          && style.raster().colorizer() != null
          && style.raster().colorizer().stops() != null) {
        for (GisStyleConfig.ColorStop stop : style.raster().colorizer().stops()) {
          String label =
              (stop.label() != null && !stop.label().isBlank())
                  ? stop.label().trim()
                  : String.valueOf(stop.value());
          items.add(
              new LegendItem(
                  label,
                  "raster",
                  stop.color(),
                  stop.opacity() == null ? 1.0 : stop.opacity(),
                  null,
                  null,
                  null,
                  null,
                  null,
                  null,
                  stop.value(),
                  null));
        }
      }
      return new GisLayerLegendView(
          layer.getId(),
          layer.getSlug(),
          layer.getName(),
          layer.getStyleVersion(),
          "raster",
          null,
          items);
    }

    String renderMode =
        (style == null || style.renderMode() == null || style.renderMode().isBlank())
            ? "single"
            : style.renderMode().trim().toLowerCase(Locale.ROOT);
    GisStyleConfig.PolygonStyle poly = style == null ? null : style.polygon();
    GisStyleConfig.LineStyle line = style == null ? null : style.line();
    GisStyleConfig.PointStyle point = style == null ? null : style.point();

    String baseFill =
        poly != null && poly.fillColor() != null
            ? poly.fillColor()
            : (style != null && style.fillColor() != null ? style.fillColor() : "#3B82F6");
    double baseFillOpacity =
        poly != null && poly.fillOpacity() != null
            ? poly.fillOpacity()
            : (style != null && style.fillOpacity() != null ? style.fillOpacity() : 0.45);
    String baseStroke =
        poly != null && poly.strokeColor() != null
            ? poly.strokeColor()
            : (line != null && line.color() != null
                ? line.color()
                : (style != null && style.strokeColor() != null ? style.strokeColor() : "#1D4ED8"));
    double baseStrokeWidth =
        poly != null && poly.strokeWidth() != null
            ? poly.strokeWidth()
            : (line != null && line.width() != null
                ? line.width()
                : (style != null && style.strokeWidth() != null ? style.strokeWidth() : 1.2));
    String baseDash =
        poly != null && poly.strokeDashStyle() != null
            ? poly.strokeDashStyle()
            : (line != null && line.dashStyle() != null ? line.dashStyle() : "solid");
    String basePointShape = point != null && point.shape() != null ? point.shape() : "circle";
    double basePointSize = point != null && point.size() != null ? point.size() : 8.0;
    String basePattern = poly != null && poly.fillPattern() != null ? poly.fillPattern() : "solid";

    if ("categorized".equals(renderMode) && style != null && style.categorized() != null) {
      GisStyleConfig.CategorizedStyle cat = style.categorized();
      List<LegendItem> items = new ArrayList<>();
      if (cat.items() != null) {
        for (GisStyleConfig.CategoryItem item : cat.items()) {
          String label =
              (item.label() != null && !item.label().isBlank())
                  ? item.label().trim()
                  : String.valueOf(item.value());
          items.add(
              legendItemFromOverride(
                  label,
                  geometryHint,
                  baseFill,
                  baseFillOpacity,
                  baseStroke,
                  baseStrokeWidth,
                  baseDash,
                  basePointShape,
                  basePointSize,
                  basePattern,
                  item.symbol(),
                  null,
                  null));
        }
      }
      if (cat.showOther() == null || cat.showOther()) {
        String otherLabel =
            (cat.otherLabel() != null && !cat.otherLabel().isBlank())
                ? cat.otherLabel().trim()
                : "其他";
        items.add(
            legendItemFromOverride(
                otherLabel,
                geometryHint,
                baseFill,
                baseFillOpacity,
                baseStroke,
                baseStrokeWidth,
                baseDash,
                basePointShape,
                basePointSize,
                basePattern,
                cat.otherSymbol(),
                null,
                null));
      }
      return new GisLayerLegendView(
          layer.getId(),
          layer.getSlug(),
          layer.getName(),
          layer.getStyleVersion(),
          "categorized",
          cat.field(),
          items);
    }

    if ("graduated".equals(renderMode) && style != null && style.graduated() != null) {
      GisStyleConfig.GraduatedStyle grad = style.graduated();
      List<LegendItem> items = new ArrayList<>();
      if (grad.breaks() != null) {
        for (GisStyleConfig.GraduatedBreak br : grad.breaks()) {
          String label =
              (br.label() != null && !br.label().isBlank())
                  ? br.label().trim()
                  : formatRangeLabel(br.min(), br.max());
          items.add(
              legendItemFromOverride(
                  label,
                  geometryHint,
                  baseFill,
                  baseFillOpacity,
                  baseStroke,
                  baseStrokeWidth,
                  baseDash,
                  basePointShape,
                  basePointSize,
                  basePattern,
                  br.symbol(),
                  br.min(),
                  br.max()));
        }
      }
      if (Boolean.TRUE.equals(grad.showOther())) {
        String otherLabel =
            (grad.otherLabel() != null && !grad.otherLabel().isBlank())
                ? grad.otherLabel().trim()
                : "其他";
        items.add(
            legendItemFromOverride(
                otherLabel,
                geometryHint,
                baseFill,
                baseFillOpacity,
                baseStroke,
                baseStrokeWidth,
                baseDash,
                basePointShape,
                basePointSize,
                basePattern,
                grad.otherSymbol(),
                null,
                null));
      }
      return new GisLayerLegendView(
          layer.getId(),
          layer.getSlug(),
          layer.getName(),
          layer.getStyleVersion(),
          "graduated",
          grad.field(),
          items);
    }

    if ("rule_based".equals(renderMode) && style != null && style.ruleBased() != null) {
      GisStyleConfig.RuleBasedStyle rb = style.ruleBased();
      List<LegendItem> items = new ArrayList<>();
      if (rb.rules() != null) {
        for (GisStyleConfig.StyleRule rule : rb.rules()) {
          if (rule == null || Boolean.FALSE.equals(rule.enabled())) {
            continue;
          }
          String label =
              (rule.name() != null && !rule.name().isBlank()) ? rule.name().trim() : "未命名规则";
          items.add(
              legendItemFromOverride(
                  label,
                  geometryHint,
                  baseFill,
                  baseFillOpacity,
                  baseStroke,
                  baseStrokeWidth,
                  baseDash,
                  basePointShape,
                  basePointSize,
                  basePattern,
                  rule.symbol(),
                  null,
                  null));
        }
      }
      if (Boolean.TRUE.equals(rb.showOther())) {
        String otherLabel =
            (rb.otherLabel() != null && !rb.otherLabel().isBlank()) ? rb.otherLabel().trim() : "其他";
        items.add(
            legendItemFromOverride(
                otherLabel,
                geometryHint,
                baseFill,
                baseFillOpacity,
                baseStroke,
                baseStrokeWidth,
                baseDash,
                basePointShape,
                basePointSize,
                basePattern,
                rb.otherSymbol(),
                null,
                null));
      }
      return new GisLayerLegendView(
          layer.getId(),
          layer.getSlug(),
          layer.getName(),
          layer.getStyleVersion(),
          "rule_based",
          null,
          items);
    }

    return new GisLayerLegendView(
        layer.getId(),
        layer.getSlug(),
        layer.getName(),
        layer.getStyleVersion(),
        "single",
        null,
        List.of(
            new LegendItem(
                layer.getName(),
                geometryHint,
                baseFill,
                baseFillOpacity,
                baseStroke,
                baseStrokeWidth,
                baseDash,
                basePointShape,
                basePointSize,
                basePattern,
                null,
                null)));
  }

  private static LegendItem legendItemFromOverride(
      String label,
      String geometryHint,
      String baseFill,
      double baseFillOpacity,
      String baseStroke,
      double baseStrokeWidth,
      String baseDash,
      String basePointShape,
      double basePointSize,
      String basePattern,
      GisStyleConfig.SymbolOverride ov,
      Double min,
      Double max) {
    if (ov == null) {
      return new LegendItem(
          label,
          geometryHint,
          baseFill,
          baseFillOpacity,
          baseStroke,
          baseStrokeWidth,
          baseDash,
          basePointShape,
          basePointSize,
          basePattern,
          min,
          max);
    }
    return new LegendItem(
        label,
        geometryHint,
        ov.fillColor() != null && !ov.fillColor().isBlank() ? ov.fillColor() : baseFill,
        ov.fillOpacity() != null ? ov.fillOpacity() : baseFillOpacity,
        ov.strokeColor() != null && !ov.strokeColor().isBlank() ? ov.strokeColor() : baseStroke,
        ov.strokeWidth() != null ? ov.strokeWidth() : baseStrokeWidth,
        ov.dashStyle() != null && !ov.dashStyle().isBlank() ? ov.dashStyle() : baseDash,
        ov.pointShape() != null && !ov.pointShape().isBlank() ? ov.pointShape() : basePointShape,
        ov.pointSize() != null ? ov.pointSize() : basePointSize,
        ov.fillPattern() != null && !ov.fillPattern().isBlank() ? ov.fillPattern() : basePattern,
        min,
        max);
  }

  private static String formatRangeLabel(Double min, Double max) {
    if (min == null && max == null) {
      return "全部";
    }
    if (min == null) {
      return "< " + max;
    }
    if (max == null) {
      return "≥ " + min;
    }
    return min + " – " + max;
  }

  private GisStyleConfig parseStyleConfig(String styleJson) {
    if (styleJson == null || styleJson.isBlank()) {
      return null;
    }
    try {
      return objectMapper.readValue(styleJson, GisStyleConfig.class);
    } catch (RuntimeException ex) {
      return null;
    }
  }

  @Override
  @Transactional
  public GisLayerAdminView create(GisLayerSaveRequest request) {
    GisDataset dataset = requireReadyDataset(request.datasetId());
    validateCategoryMatchesService(dataset.getCategory(), request.serviceType());
    String slug = request.slug().trim();
    ensureSlugAvailable(slug, null);
    int minZoom = request.minZoom() == null ? 0 : request.minZoom();
    int maxZoom = request.maxZoom() == null ? 18 : request.maxZoom();
    if (minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, "minZoom 不能大于 maxZoom");
    }

    Long validFolderId = folderService.validateFolderId(request.folderId(), FOLDER_SCOPE);
    String serviceVersion = resolveServiceVersion(request.serviceType(), request.serviceVersion());
    GisLayer layer = new GisLayer();
    layer.setTenantId(dataset.getTenantId() == null ? 0L : dataset.getTenantId());
    layer.setFolderId(validFolderId);
    layer.setDatasetId(dataset.getId());
    layer.setSlug(slug);
    layer.setName(request.name().trim());
    layer.setServiceType(request.serviceType());
    layer.setServiceVersion(serviceVersion);
    layer.setStyleVersion(1);
    layer.setVisibility(request.visibility() == null ? "public" : request.visibility());
    layer.setMinZoom(minZoom);
    layer.setMaxZoom(maxZoom);
    layer.setEnabled(request.enabled() == null || request.enabled());
    layerMapper.insert(layer);

    if ("geology_model".equals(request.serviceType())) {
      GisGeologyStyleConfig normalized =
          normalizeGeologyStyle(request.geologyStyle(), layer.getTenantId());
      layer.setStyleJson(serializeObject(normalized, "地质样式配置序列化失败"));
      layerMapper.updateById(layer);
    } else if ("3dtiles".equals(request.serviceType()) && request.whiteModelStyle() != null) {
      GisWhiteModelStyleConfig normalized = normalizeWhiteModelStyle(request.whiteModelStyle());
      layer.setStyleJson(serializeObject(normalized, "白模样式配置序列化失败"));
      layerMapper.updateById(layer);
    } else if (request.style() != null
        && supportsMapnikStyle(request.serviceType())
        && !isPreTiledImagery(dataset)) {
      layer.setStyleKey(persistStyleXml(layer.getId(), 1, dataset, request.style(), slug));
      layer.setStyleJson(serializeStyle(request.style()));
      layerMapper.updateById(layer);
    } else if (request.style() != null
        && supportsVectorJsonStyleOnly(dataset, request.serviceType())) {
      styleBuilder.validateVectorStyle(request.style());
      layer.setStyleJson(serializeStyle(request.style()));
      layerMapper.updateById(layer);
    }
    GisLayer saved = layerMapper.selectById(layer.getId());
    Map<Long, String> folderNames = saved == null ? Map.of() : loadFolderNames(List.of(saved));
    return saved == null
        ? null
        : toAdminView(saved, resolveFolderName(folderNames, saved.getFolderId()));
  }

  @Override
  @Transactional
  public GisLayerAdminView update(Long id, GisLayerSaveRequest request) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    GisDataset dataset = requireReadyDataset(request.datasetId());
    validateCategoryMatchesService(dataset.getCategory(), request.serviceType());
    String slug = request.slug().trim();
    ensureSlugAvailable(slug, id);
    int minZoom = request.minZoom() == null ? layer.getMinZoom() : request.minZoom();
    int maxZoom = request.maxZoom() == null ? layer.getMaxZoom() : request.maxZoom();
    if (minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, "minZoom 不能大于 maxZoom");
    }

    String previousServiceType = layer.getServiceType();
    String requestedVersion = request.serviceVersion();
    String serviceVersion =
        (requestedVersion == null || requestedVersion.isBlank())
                && request.serviceType().equals(previousServiceType)
            ? effectiveServiceVersion(layer)
            : resolveServiceVersion(request.serviceType(), requestedVersion);

    boolean clearFolder = false;
    if (request.folderId() != null) {
      if (request.folderId() == 0L) {
        layer.setFolderId(null);
        clearFolder = true;
      } else {
        layer.setFolderId(folderService.validateFolderId(request.folderId(), FOLDER_SCOPE));
      }
    }
    layer.setDatasetId(dataset.getId());
    layer.setSlug(slug);
    layer.setName(request.name().trim());
    layer.setServiceType(request.serviceType());
    layer.setServiceVersion(serviceVersion);
    if (request.visibility() != null) {
      layer.setVisibility(request.visibility());
    }
    layer.setMinZoom(minZoom);
    layer.setMaxZoom(maxZoom);
    if (request.enabled() != null) {
      layer.setEnabled(request.enabled());
    }
    if ("geology_model".equals(request.serviceType())) {
      if (request.geologyStyle() != null) {
        GisGeologyStyleConfig normalized =
            normalizeGeologyStyle(request.geologyStyle(), layer.getTenantId());
        int nextVersion = (layer.getStyleVersion() == null ? 1 : layer.getStyleVersion()) + 1;
        layer.setStyleJson(serializeObject(normalized, "地质样式配置序列化失败"));
        layer.setStyleVersion(nextVersion);
      }
    } else if ("3dtiles".equals(request.serviceType())) {
      if (request.whiteModelStyle() != null) {
        GisWhiteModelStyleConfig normalized = normalizeWhiteModelStyle(request.whiteModelStyle());
        int nextVersion = (layer.getStyleVersion() == null ? 1 : layer.getStyleVersion()) + 1;
        layer.setStyleJson(serializeObject(normalized, "白模样式配置序列化失败"));
        layer.setStyleVersion(nextVersion);
      }
    } else if (request.style() != null
        && supportsMapnikStyle(request.serviceType())
        && !isPreTiledImagery(dataset)) {
      int nextVersion = (layer.getStyleVersion() == null ? 1 : layer.getStyleVersion()) + 1;
      layer.setStyleKey(persistStyleXml(id, nextVersion, dataset, request.style(), slug));
      layer.setStyleJson(serializeStyle(request.style()));
      layer.setStyleVersion(nextVersion);
    } else if (request.style() != null
        && supportsVectorJsonStyleOnly(dataset, request.serviceType())) {
      styleBuilder.validateVectorStyle(request.style());
      int nextVersion = (layer.getStyleVersion() == null ? 1 : layer.getStyleVersion()) + 1;
      layer.setStyleJson(serializeStyle(request.style()));
      layer.setStyleVersion(nextVersion);
    }
    layer.setUpdatedAt(OffsetDateTime.now());
    layerMapper.updateById(layer);
    if (clearFolder) {
      layerMapper.update(
          null,
          new LambdaUpdateWrapper<GisLayer>()
              .eq(GisLayer::getId, id)
              .set(GisLayer::getFolderId, null));
    }
    Map<Long, String> folderNames = loadFolderNames(List.of(layer));
    return toAdminView(layer, resolveFolderName(folderNames, layer.getFolderId()));
  }

  @Override
  @Transactional
  public int batchMove(GisBatchMoveFolderRequest request) {
    Long targetFolderId = folderService.validateFolderId(request.folderId(), FOLDER_SCOPE);
    List<Long> ids = request.ids().stream().filter(Objects::nonNull).distinct().toList();
    if (ids.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "待移动 ID 列表不能为空");
    }
    return layerMapper.update(
        null,
        new LambdaUpdateWrapper<GisLayer>()
            .in(GisLayer::getId, ids)
            .set(GisLayer::getFolderId, targetFolderId)
            .set(GisLayer::getUpdatedAt, OffsetDateTime.now()));
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    layerMapper.deleteById(id);
    if (layer.getStyleKey() != null && !layer.getStyleKey().isBlank()) {
      storageClient.deleteObject(stylesBucket, layer.getStyleKey());
    }
  }

  private void validateCategoryMatchesService(String category, String serviceType) {
    boolean valid =
        switch (category) {
          case "vector" ->
              "wms_wmts".equals(serviceType)
                  || "wfs".equals(serviceType)
                  || "mvt".equals(serviceType);
          case "imagery" -> "wms_wmts".equals(serviceType);
          case "terrain" -> "terrain".equals(serviceType);
          case "model_3d" -> "3dtiles".equals(serviceType) || "three_model".equals(serviceType);
          case "gravity_field" -> "gravity_field".equals(serviceType);
          case "geology" -> "geology_model".equals(serviceType);
          default -> false;
        };
    if (!valid) {
      throw new BizException(
          ErrorCode.VALIDATION, "资产类别 " + category + " 不支持发布为服务类型 " + serviceType);
    }
  }

  private String buildServiceUrl(GisLayer layer, GisDataset dataset, int version) {
    return switch (layer.getServiceType()) {
      case "wms_wmts" -> mapBaseUrl + "/tiles/" + layer.getSlug() + "/{z}/{x}/{y}.png?v=" + version;
      case "wfs" ->
          mapBaseUrl
              + "/ogc/wfs?service=WFS&version="
              + effectiveServiceVersion(layer)
              + "&typenames="
              + layer.getSlug();
      case "mvt" -> mapBaseUrl + "/mvt/" + layer.getSlug() + "/{z}/{x}/{y}.pbf?v=" + version;
      case "terrain" -> mapBaseUrl + "/terrain/" + layer.getSlug() + "/layer.json?v=" + version;
      case "3dtiles" -> {
        String suffix =
            (dataset != null && dataset.getArtifactKey() != null)
                ? dataset.getArtifactKey()
                : layer.getSlug() + "/tileset.json";
        yield mapBaseUrl + "/3dtiles/" + suffix + "?v=" + version;
      }
      case "three_model" -> {
        String suffix =
            (dataset != null
                    && dataset.getArtifactKey() != null
                    && !dataset.getArtifactKey().isBlank())
                ? dataset.getArtifactKey()
                : layer.getSlug() + "/model.glb";
        yield mapBaseUrl + "/models/" + suffix + "?v=" + version;
      }
      case "gravity_field" ->
          mapBaseUrl + "/gravity/" + layer.getSlug() + "/manifest.json?v=" + version;
      case "geology_model" ->
          mapBaseUrl + "/geology/" + layer.getId() + "/manifest.json?v=" + version;
      default -> "";
    };
  }

  private static boolean supportsMapnikStyle(String serviceType) {
    return "wms_wmts".equals(serviceType);
  }

  /** 判断是否为仅持久化 styleJson（不生成 Mapnik XML）的矢量服务类型。 */
  private static boolean supportsVectorJsonStyleOnly(GisDataset dataset, String serviceType) {
    return dataset != null
        && "vector".equals(dataset.getCategory())
        && ("mvt".equals(serviceType) || "wfs".equals(serviceType));
  }

  /** 判断是否为已静态预切片的栅格数据集（无需生成 Mapnik GDAL 样式 XML）。 */
  private static boolean isPreTiledImagery(GisDataset dataset) {
    return dataset != null
        && "imagery".equals(dataset.getCategory())
        && dataset.getArtifactKey() != null
        && dataset.getArtifactKey().startsWith("tiles/");
  }

  private GisDataset requireReadyDataset(Long datasetId) {
    GisDataset dataset = datasetMapper.selectById(datasetId);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    if (!"ready".equals(dataset.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的数据集允许发布图层");
    }
    return dataset;
  }

  private void ensureSlugAvailable(String slug, Long excludeId) {
    LambdaQueryWrapper<GisLayer> wrapper =
        new LambdaQueryWrapper<GisLayer>()
            .eq(GisLayer::getSlug, slug)
            .ne(excludeId != null, GisLayer::getId, excludeId);
    if (layerMapper.selectCount(wrapper) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "图层 slug 已存在");
    }
  }

  private String persistStyleXml(
      Long layerId, int version, GisDataset dataset, GisStyleConfig style, String slug) {
    String xml = styleBuilder.build(dataset, style, slug);
    Map<String, String> markerAssets = styleBuilder.requiredMarkerAssets(style);
    if (markerAssets != null && !markerAssets.isEmpty()) {
      for (Map.Entry<String, String> entry : markerAssets.entrySet()) {
        String markerKey = "styles/" + entry.getKey();
        byte[] svgBytes = entry.getValue().getBytes(StandardCharsets.UTF_8);
        try {
          storageClient.putObject(
              stylesBucket,
              markerKey,
              new ByteArrayInputStream(svgBytes),
              svgBytes.length,
              "image/svg+xml");
        } catch (IOException ex) {
          throw new BizException(ErrorCode.INTERNAL, "点符号素材写入对象存储失败");
        }
      }
    }
    byte[] bytes = xml.getBytes(StandardCharsets.UTF_8);
    String styleKey = "styles/layer_" + layerId + "_v" + version + ".xml";
    try {
      storageClient.putObject(
          stylesBucket, styleKey, new ByteArrayInputStream(bytes), bytes.length, "application/xml");
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "样式文件写入对象存储失败");
    }
    return styleKey;
  }

  private static String normalizeBaseUrl(String baseUrl) {
    if (baseUrl == null || baseUrl.isBlank()) {
      return "";
    }
    String trimmed = baseUrl.trim();
    return trimmed.endsWith("/") ? trimmed.substring(0, trimmed.length() - 1) : trimmed;
  }

  private String serializeStyle(GisStyleConfig style) {
    return serializeObject(style, "样式配置序列化失败");
  }

  private String serializeObject(Object value, String errorMessage) {
    try {
      return objectMapper.writeValueAsString(value);
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, errorMessage);
    }
  }

  private GisGeologyStyleConfig normalizeGeologyStyle(GisGeologyStyleConfig input, Long tenantId) {
    long safeTenantId = tenantId == null ? 0L : tenantId;
    Long schemeId = input == null ? null : input.schemeId();
    if (schemeId != null) {
      if (geologySchemeMapper.selectById(schemeId) == null) {
        throw new BizException(ErrorCode.VALIDATION, "关联配色方案不存在: " + schemeId);
      }
    } else {
      GisGeologyScheme defaultScheme =
          geologySchemeMapper.selectOne(
              new LambdaQueryWrapper<GisGeologyScheme>()
                  .eq(GisGeologyScheme::getTenantId, safeTenantId)
                  .eq(GisGeologyScheme::getIsDefault, true)
                  .last("LIMIT 1"));
      schemeId = defaultScheme == null ? null : defaultScheme.getId();
    }

    String displayMode =
        (input == null || input.displayMode() == null || input.displayMode().isBlank())
            ? "scheme"
            : input.displayMode().trim();
    if (!GEOLOGY_DISPLAY_MODES.contains(displayMode)) {
      throw new BizException(ErrorCode.VALIDATION, "displayMode 仅支持 scheme 或 solid");
    }

    double verticalExaggeration =
        (input == null || input.verticalExaggeration() == null)
            ? 1.0
            : input.verticalExaggeration();
    if (!Double.isFinite(verticalExaggeration) || verticalExaggeration <= 0.0) {
      throw new BizException(ErrorCode.VALIDATION, "verticalExaggeration 必须为大于 0 的有限数值");
    }

    Map<String, GisGeologyStyleConfig.LayerOverride> overrides = new LinkedHashMap<>();
    if (input != null && input.layerOverrides() != null) {
      for (Map.Entry<String, GisGeologyStyleConfig.LayerOverride> entry :
          input.layerOverrides().entrySet()) {
        String code = entry.getKey() == null ? "" : entry.getKey().trim();
        GisGeologyStyleConfig.LayerOverride ov = entry.getValue();
        if (code.isEmpty() || ov == null) {
          continue;
        }
        String fillMode =
            ov.fillMode() == null || ov.fillMode().isBlank() ? null : ov.fillMode().trim();
        if (fillMode != null && !GEOLOGY_FILL_MODES.contains(fillMode)) {
          throw new BizException(
              ErrorCode.VALIDATION,
              "layerOverrides." + code + ".fillMode 仅支持 solid/texture/tinted_texture");
        }
        String color = ov.color() == null || ov.color().isBlank() ? null : ov.color().trim();
        if (color != null && !HEX_COLOR_PATTERN.matcher(color).matches()) {
          throw new BizException(
              ErrorCode.VALIDATION, "layerOverrides." + code + ".color 必须为合法 Hex 颜色");
        }
        if (ov.uvScale() != null && (!Double.isFinite(ov.uvScale()) || ov.uvScale() <= 0.0)) {
          throw new BizException(
              ErrorCode.VALIDATION, "layerOverrides." + code + ".uvScale 必须大于 0");
        }
        if (ov.opacity() != null
            && (!Double.isFinite(ov.opacity()) || ov.opacity() < 0.0 || ov.opacity() > 1.0)) {
          throw new BizException(
              ErrorCode.VALIDATION, "layerOverrides." + code + ".opacity 必须在 [0, 1] 范围内");
        }
        overrides.put(
            code,
            new GisGeologyStyleConfig.LayerOverride(
                fillMode,
                color == null ? null : color.toUpperCase(),
                ov.textureId(),
                ov.uvScale(),
                ov.opacity(),
                ov.visible()));
      }
    }

    return new GisGeologyStyleConfig(schemeId, displayMode, verticalExaggeration, overrides);
  }

  private static String normalizeHexColor(String raw, String fallback, String label) {
    if (raw == null || raw.isBlank()) {
      return fallback;
    }
    String trimmed = raw.trim();
    if (!HEX_COLOR_PATTERN.matcher(trimmed).matches()) {
      throw new BizException(ErrorCode.VALIDATION, label + "格式不正确，请填写十六进制颜色（如 #3B82F6）");
    }
    if (trimmed.length() == 4) {
      return ("#"
              + trimmed.charAt(1)
              + trimmed.charAt(1)
              + trimmed.charAt(2)
              + trimmed.charAt(2)
              + trimmed.charAt(3)
              + trimmed.charAt(3))
          .toUpperCase(Locale.ROOT);
    }
    return trimmed.toUpperCase(Locale.ROOT);
  }

  private static GisWhiteModelStyleConfig normalizeWhiteModelStyle(GisWhiteModelStyleConfig raw) {
    String colorMode =
        raw.colorMode() == null || raw.colorMode().isBlank()
            ? "solid"
            : raw.colorMode().trim().toLowerCase(Locale.ROOT);
    if (!WHITE_MODEL_COLOR_MODES.contains(colorMode)) {
      throw new BizException(ErrorCode.VALIDATION, "白模着色模式仅支持单色或按高度色带");
    }
    String solidColor = normalizeHexColor(raw.solidColor(), "#E2E8F0", "单色填充颜色");
    String defaultColor = normalizeHexColor(raw.defaultColor(), "#CBD5E1", "缺失高度默认颜色");
    double heightScale = raw.heightScale() == null ? 1.0 : raw.heightScale();
    if (!Double.isFinite(heightScale) || heightScale <= 0.0) {
      throw new BizException(ErrorCode.VALIDATION, "高度倍率必须是大于 0 的数值");
    }
    double opacity = raw.opacity() == null ? 1.0 : raw.opacity();
    if (!Double.isFinite(opacity) || opacity < 0.05 || opacity > 1.0) {
      throw new BizException(ErrorCode.VALIDATION, "不透明度必须在 0.05 到 1 之间");
    }
    String heightField =
        raw.heightField() == null || raw.heightField().isBlank() ? null : raw.heightField().trim();
    if (heightField != null && !FIELD_NAME_PATTERN.matcher(heightField).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "高度字段名称格式不正确");
    }
    String colorRamp =
        raw.colorRamp() == null || raw.colorRamp().isBlank() ? "viridis" : raw.colorRamp().trim();
    boolean reverseRamp = Boolean.TRUE.equals(raw.reverseRamp());
    List<GisWhiteModelStyleConfig.HeightStop> stops = new ArrayList<>();
    if (raw.stops() != null) {
      Double prevHeight = null;
      for (int i = 0; i < raw.stops().size(); i++) {
        GisWhiteModelStyleConfig.HeightStop stop = raw.stops().get(i);
        if (stop == null || stop.height() == null || !Double.isFinite(stop.height())) {
          throw new BizException(ErrorCode.VALIDATION, "第 " + (i + 1) + " 个高度分段的数值不正确");
        }
        if (prevHeight != null && stop.height() <= prevHeight) {
          throw new BizException(ErrorCode.VALIDATION, "第 " + (i + 1) + " 个高度分段的数值必须大于上一档");
        }
        String color = normalizeHexColor(stop.color(), "#3B82F6", "第 " + (i + 1) + " 个高度分段颜色");
        stops.add(new GisWhiteModelStyleConfig.HeightStop(stop.height(), color));
        prevHeight = stop.height();
      }
    }
    if ("height_ramp".equals(colorMode)) {
      if (heightField == null) {
        throw new BizException(ErrorCode.VALIDATION, "按高度色带着色时请选择高度属性字段");
      }
      if (stops.size() < 2) {
        throw new BizException(ErrorCode.VALIDATION, "按高度色带着色时至少需要 2 个高度分段");
      }
    }
    return new GisWhiteModelStyleConfig(
        colorMode,
        solidColor,
        heightField,
        heightScale,
        colorRamp,
        reverseRamp,
        List.copyOf(stops),
        defaultColor,
        opacity);
  }

  private static String resolveServiceVersion(String serviceType, String requestedVersion) {
    List<String> allowed = SUPPORTED_SERVICE_VERSIONS.getOrDefault(serviceType, List.of());
    if (allowed.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的服务类型: " + serviceType);
    }
    if (requestedVersion == null || requestedVersion.isBlank()) {
      return allowed.getFirst();
    }
    String normalized = requestedVersion.trim();
    if (!allowed.contains(normalized)) {
      throw new BizException(
          ErrorCode.VALIDATION, "服务类型 " + serviceType + " 仅支持版本: " + String.join(" / ", allowed));
    }
    return normalized;
  }

  private static String effectiveServiceVersion(GisLayer layer) {
    if (layer.getServiceVersion() != null && !layer.getServiceVersion().isBlank()) {
      return layer.getServiceVersion();
    }
    List<String> allowed =
        SUPPORTED_SERVICE_VERSIONS.getOrDefault(layer.getServiceType(), List.of("1.0"));
    return allowed.getFirst();
  }

  private static List<String> supportedEnginesFor(String serviceType) {
    if (serviceType == null) {
      return List.of("openlayers");
    }
    return SUPPORTED_ENGINES.getOrDefault(serviceType, List.of("openlayers"));
  }

  private Map<Long, String> loadFolderNames(List<GisLayer> layers) {
    Set<Long> folderIds =
        layers.stream()
            .map(GisLayer::getFolderId)
            .filter(Objects::nonNull)
            .collect(Collectors.toSet());
    if (folderIds.isEmpty()) {
      return Map.of();
    }
    Map<Long, String> resolved = folderService.resolveFolderNames(folderIds);
    return resolved == null ? Map.of() : resolved;
  }

  private static String resolveFolderName(Map<Long, String> folderNames, Long folderId) {
    if (folderId == null || folderNames == null || folderNames.isEmpty()) {
      return null;
    }
    return folderNames.get(folderId);
  }

  private static GisLayerAdminView toAdminView(GisLayer layer, String folderName) {
    return new GisLayerAdminView(
        layer.getId(),
        layer.getTenantId(),
        layer.getFolderId(),
        folderName,
        layer.getDatasetId(),
        layer.getSlug(),
        layer.getName(),
        layer.getServiceType(),
        effectiveServiceVersion(layer),
        layer.getStyleKey(),
        layer.getStyleJson(),
        layer.getStyleVersion(),
        layer.getVisibility(),
        layer.getMinZoom(),
        layer.getMaxZoom(),
        layer.getEnabled(),
        layer.getCreatedAt(),
        layer.getUpdatedAt(),
        supportedEnginesFor(layer.getServiceType()));
  }
}
