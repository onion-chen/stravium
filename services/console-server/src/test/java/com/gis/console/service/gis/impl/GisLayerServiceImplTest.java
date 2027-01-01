package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.GisGeologyScheme;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.dto.GisGeologyStyleConfig;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.dto.GisWhiteModelStyleConfig;
import com.gis.console.entity.gis.vo.GisCatalogFolderNodeView;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
import com.gis.console.entity.gis.vo.GisLayerPreviewView;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.service.gis.GisApiKeyService;
import com.gis.console.service.gis.GisApiKeyService.ResolvedApiKey;
import com.gis.console.service.gis.GisFolderService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.util.List;
import java.util.Set;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.ObjectMapper;

class GisLayerServiceImplTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    TableInfoHelper.initTableInfo(
        new MapperBuilderAssistant(new MybatisConfiguration(), ""), GisLayer.class);
  }

  private GisLayerServiceImpl createService(
      GisLayerMapper layerMapper, GisDatasetMapper datasetMapper) {
    return new GisLayerServiceImpl(
        layerMapper,
        datasetMapper,
        mock(GisGeologySchemeMapper.class),
        mock(GisFolderService.class),
        mock(GisApiKeyService.class),
        mock(MapnikStyleBuilder.class),
        mock(ObjectStorageClient.class),
        new StorageProperties(),
        new ObjectMapper(),
        "");
  }

  private static GisDataset readyDataset(Long id, String category, String artifactKey) {
    GisDataset dataset = new GisDataset();
    dataset.setId(id);
    dataset.setTenantId(0L);
    dataset.setCategory(category);
    dataset.setArtifactKey(artifactKey);
    dataset.setStatus("ready");
    return dataset;
  }

  @Test
  void publishesThreeModelAndGravityFieldLayersAndBuildsServiceUrls() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset threeDataset = readyDataset(11L, "model_3d", "three/11/model.glb");
    GisDataset model3dDataset = readyDataset(12L, "model_3d", "models/12/model.glb");
    GisDataset gravityDataset = readyDataset(13L, "gravity_field", "gravity/13/manifest.json");

    when(datasetMapper.selectById(11L)).thenReturn(threeDataset);
    when(datasetMapper.selectById(12L)).thenReturn(model3dDataset);
    when(datasetMapper.selectById(13L)).thenReturn(gravityDataset);
    when(layerMapper.selectCount(any())).thenReturn(0L);

    when(layerMapper.insert(any(GisLayer.class)))
        .thenAnswer(inv -> {
          GisLayer layer = inv.getArgument(0);
          layer.setId(layer.getDatasetId() + 100L);
          return 1;
        });

    GisLayer storedThree = new GisLayer();
    storedThree.setId(111L);
    storedThree.setDatasetId(11L);
    storedThree.setSlug("drone-glb");
    storedThree.setName("无人机模型");
    storedThree.setServiceType("three_model");
    storedThree.setServiceVersion("1.0");
    storedThree.setStyleVersion(1);
    storedThree.setVisibility("public");
    storedThree.setEnabled(true);

    GisLayer storedModelAsThree = new GisLayer();
    storedModelAsThree.setId(112L);
    storedModelAsThree.setDatasetId(12L);
    storedModelAsThree.setSlug("building-glb");
    storedModelAsThree.setName("建筑单体模型");
    storedModelAsThree.setServiceType("three_model");
    storedModelAsThree.setServiceVersion("1.0");
    storedModelAsThree.setStyleVersion(2);
    storedModelAsThree.setVisibility("public");
    storedModelAsThree.setEnabled(true);

    GisLayer storedGravity = new GisLayer();
    storedGravity.setId(113L);
    storedGravity.setDatasetId(13L);
    storedGravity.setSlug("grace-gravity");
    storedGravity.setName("GRACE 时变重力场");
    storedGravity.setServiceType("gravity_field");
    storedGravity.setServiceVersion("1.0");
    storedGravity.setStyleVersion(1);
    storedGravity.setVisibility("public");
    storedGravity.setEnabled(true);

    when(layerMapper.selectById(111L)).thenReturn(storedThree);
    when(layerMapper.selectById(112L)).thenReturn(storedModelAsThree);
    when(layerMapper.selectById(113L)).thenReturn(storedGravity);

    GisLayerServiceImpl service = createService(layerMapper, datasetMapper);

    GisLayerAdminView v1 =
        service.create(
            new GisLayerSaveRequest(
                11L, "drone-glb", "无人机模型", "three_model", null, "public", 0, 18, true, null));
    GisLayerAdminView v2 =
        service.create(
            new GisLayerSaveRequest(
                12L, "building-glb", "建筑单体模型", "three_model", "1.0", "public", 0, 18, true, null));
    GisLayerAdminView v3 =
        service.create(
            new GisLayerSaveRequest(
                13L,
                "grace-gravity",
                "GRACE 时变重力场",
                "gravity_field",
                null,
                "public",
                0,
                18,
                true,
                null));

    assertThat(v1.serviceType()).isEqualTo("three_model");
    assertThat(v1.serviceVersion()).isEqualTo("1.0");
    assertThat(v2.serviceType()).isEqualTo("three_model");
    assertThat(v2.serviceVersion()).isEqualTo("1.0");
    assertThat(v3.serviceType()).isEqualTo("gravity_field");
    assertThat(v3.serviceVersion()).isEqualTo("1.0");

    when(layerMapper.selectList(any()))
        .thenReturn(List.of(storedThree, storedModelAsThree, storedGravity));
    when(datasetMapper.selectByIds(Set.of(11L, 12L, 13L)))
        .thenReturn(List.of(threeDataset, model3dDataset, gravityDataset));

    List<GisLayerPublicView> publicLayers = service.listPublicLayers();
    assertThat(publicLayers)
        .extracting(GisLayerPublicView::slug, GisLayerPublicView::serviceUrl)
        .containsExactly(
            org.assertj.core.groups.Tuple.tuple("drone-glb", "/models/three/11/model.glb?v=1"),
            org.assertj.core.groups.Tuple.tuple("building-glb", "/models/models/12/model.glb?v=2"),
            org.assertj.core.groups.Tuple.tuple(
                "grace-gravity", "/gravity/grace-gravity/manifest.json?v=1"));
  }

  @Test
  void rejectsMismatchedCategoryAndServiceType() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    when(datasetMapper.selectById(21L)).thenReturn(readyDataset(21L, "gravity_field", null));
    when(datasetMapper.selectById(22L)).thenReturn(readyDataset(22L, "model_3d", null));

    GisLayerServiceImpl service = createService(layerMapper, datasetMapper);

    assertThatThrownBy(() ->
            service.create(
                new GisLayerSaveRequest(
                    21L, "bad-gravity", "错误组合", "wms_wmts", null, "public", 0, 18, true, null)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(() ->
            service.create(
                new GisLayerSaveRequest(
                    22L, "bad-model", "错误组合", "terrain", null, "public", 0, 18, true, null)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void populatesSupportedEnginesForAllServiceTypes() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    List<Object[]> cases =
        List.of(
            new Object[] {101L, 1L, "vector", "wms_wmts", List.of("openlayers", "cesium")},
            new Object[] {102L, 2L, "vector", "wfs", List.of("openlayers", "cesium")},
            new Object[] {103L, 3L, "vector", "mvt", List.of("openlayers")},
            new Object[] {104L, 4L, "terrain", "terrain", List.of("cesium")},
            new Object[] {105L, 5L, "model_3d", "3dtiles", List.of("cesium")},
            new Object[] {106L, 6L, "gravity_field", "gravity_field", List.of("cesium")},
            new Object[] {107L, 7L, "model_3d", "three_model", List.of("three")},
            new Object[] {108L, 8L, "geology", "geology_model", List.of("three", "cesium")});

    List<GisLayer> layers = new java.util.ArrayList<>();
    List<GisDataset> datasets = new java.util.ArrayList<>();
    for (Object[] c : cases) {
      Long layerId = (Long) c[0];
      Long datasetId = (Long) c[1];
      String category = (String) c[2];
      String serviceType = (String) c[3];

      GisLayer layer = new GisLayer();
      layer.setId(layerId);
      layer.setDatasetId(datasetId);
      layer.setSlug("layer-" + layerId);
      layer.setName("Layer " + serviceType);
      layer.setServiceType(serviceType);
      layer.setStyleVersion(1);
      layer.setVisibility("public");
      layer.setEnabled(true);
      layers.add(layer);

      datasets.add(readyDataset(datasetId, category, null));
      when(layerMapper.selectById(layerId)).thenReturn(layer);
    }

    when(layerMapper.selectList(any())).thenReturn(layers);
    when(datasetMapper.selectByIds(any())).thenReturn(datasets);

    GisLayerServiceImpl service = createService(layerMapper, datasetMapper);

    List<GisLayerPublicView> publicViews = service.listPublicLayers();
    for (int i = 0; i < cases.size(); i++) {
      Object[] c = cases.get(i);
      Long layerId = (Long) c[0];
      String serviceType = (String) c[3];
      @SuppressWarnings("unchecked")
      List<String> expected = (List<String>) c[4];

      GisLayerAdminView adminView = service.get(layerId);
      assertThat(adminView.supportedEngines()).as("admin %s", serviceType).isEqualTo(expected);

      GisLayerPublicView publicView = publicViews.get(i);
      assertThat(publicView.supportedEngines()).as("public %s", serviceType).isEqualTo(expected);
    }
  }

  @Test
  void skipsMapnikStyleGenerationForPreTiledImagery() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    MapnikStyleBuilder styleBuilder = mock(MapnikStyleBuilder.class);

    GisDataset preTiled = readyDataset(201L, "imagery", "tiles/201");
    when(datasetMapper.selectById(201L)).thenReturn(preTiled);
    when(layerMapper.selectCount(any())).thenReturn(0L);
    when(layerMapper.insert(any(GisLayer.class)))
        .thenAnswer(inv -> {
          GisLayer layer = inv.getArgument(0);
          layer.setId(301L);
          return 1;
        });

    GisLayer stored = new GisLayer();
    stored.setId(301L);
    stored.setDatasetId(201L);
    stored.setSlug("pretiled-img");
    stored.setName("预切片栅格");
    stored.setServiceType("wms_wmts");
    stored.setServiceVersion("1.3.0");
    stored.setStyleVersion(1);
    stored.setVisibility("public");
    stored.setEnabled(true);
    when(layerMapper.selectById(301L)).thenReturn(stored);

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            mock(GisFolderService.class),
            mock(GisApiKeyService.class),
            styleBuilder,
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    GisLayerAdminView created =
        service.create(
            new GisLayerSaveRequest(
                201L,
                "pretiled-img",
                "预切片栅格",
                "wms_wmts",
                null,
                "public",
                0,
                18,
                true,
                new com.gis.console.entity.gis.dto.GisStyleConfig(
                    "#3B82F6", 1.0, "#1D4ED8", 1.0, null, null)));

    assertThat(created.styleKey()).isNull();
    org.mockito.Mockito.verifyNoInteractions(styleBuilder);
  }

  @Test
  void publishesGeologyModelLayerSkipsMapnikAndIncrementsVersionOnStyleUpdate() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisGeologySchemeMapper schemeMapper = mock(GisGeologySchemeMapper.class);
    MapnikStyleBuilder styleBuilder = mock(MapnikStyleBuilder.class);

    GisDataset geoDataset = readyDataset(301L, "geology", "geology/301");
    when(datasetMapper.selectById(301L)).thenReturn(geoDataset);
    when(layerMapper.selectCount(any())).thenReturn(0L);

    GisGeologyScheme defaultScheme = new GisGeologyScheme();
    defaultScheme.setId(1L);
    defaultScheme.setIsDefault(true);
    when(schemeMapper.selectOne(any())).thenReturn(defaultScheme);
    when(schemeMapper.selectById(1L)).thenReturn(defaultScheme);

    final GisLayer[] savedHolder = new GisLayer[1];
    when(layerMapper.insert(any(GisLayer.class)))
        .thenAnswer(inv -> {
          GisLayer layer = inv.getArgument(0);
          layer.setId(401L);
          savedHolder[0] = layer;
          return 1;
        });
    when(layerMapper.selectById(401L)).thenAnswer(inv -> savedHolder[0]);
    when(layerMapper.selectList(any())).thenAnswer(inv -> List.of(savedHolder[0]));
    when(datasetMapper.selectByIds(any())).thenReturn(List.of(geoDataset));

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            schemeMapper,
            mock(GisFolderService.class),
            mock(GisApiKeyService.class),
            styleBuilder,
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    GisLayerAdminView created =
        service.create(
            new GisLayerSaveRequest(
                301L,
                "site-geology",
                "场地钻孔地质模型",
                "geology_model",
                null,
                "public",
                0,
                18,
                true,
                null,
                null));

    assertThat(created.serviceType()).isEqualTo("geology_model");
    assertThat(created.serviceVersion()).isEqualTo("1.0");
    assertThat(created.styleKey()).isNull();
    assertThat(created.supportedEngines()).containsExactly("three", "cesium");
    assertThat(created.styleJson())
        .contains("\"schemeId\":1")
        .contains("\"displayMode\":\"scheme\"")
        .contains("\"verticalExaggeration\":1.0");
    org.mockito.Mockito.verifyNoInteractions(styleBuilder);

    List<GisLayerPublicView> publicLayers = service.listPublicLayers();
    assertThat(publicLayers.getFirst().serviceUrl()).isEqualTo("/geology/401/manifest.json?v=1");

    GisGeologyStyleConfig updatedStyle =
        new GisGeologyStyleConfig(
            1L,
            "solid",
            2.5,
            java.util.Map.of(
                "Q4ml",
                new GisGeologyStyleConfig.LayerOverride("solid", "#c8a97e", null, 1.0, 0.9, true)));
    GisLayerAdminView updated =
        service.update(
            401L,
            new GisLayerSaveRequest(
                301L,
                "site-geology",
                "场地钻孔地质模型",
                "geology_model",
                "1.0",
                "public",
                0,
                18,
                true,
                null,
                updatedStyle));

    assertThat(updated.styleVersion()).isEqualTo(2);
    assertThat(updated.styleJson())
        .contains("\"displayMode\":\"solid\"")
        .contains("\"verticalExaggeration\":2.5")
        .contains("#C8A97E");
  }

  @Test
  void batchMoveValidatesLayerScopeAndUpdatesLayers() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);
    when(folderService.validateFolderId(8L, "layer")).thenReturn(8L);
    when(layerMapper.update(org.mockito.Mockito.isNull(), any())).thenReturn(3);

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            mock(GisDatasetMapper.class),
            mock(GisGeologySchemeMapper.class),
            folderService,
            mock(GisApiKeyService.class),
            mock(MapnikStyleBuilder.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    int moved =
        service.batchMove(
            new com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest(List.of(1L, 2L, 3L), 8L));
    assertThat(moved).isEqualTo(3);
    org.mockito.Mockito.verify(folderService).validateFolderId(8L, "layer");
    org.mockito.Mockito.verify(layerMapper).update(org.mockito.Mockito.isNull(), any());
  }

  @Test
  void filtersOpenLayersByApiKeyPermissionsAndPopulatesFolderName() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);
    GisApiKeyService apiKeyService = mock(GisApiKeyService.class);

    GisLayer authorized = new GisLayer();
    authorized.setId(501L);
    authorized.setTenantId(0L);
    authorized.setFolderId(11L);
    authorized.setDatasetId(51L);
    authorized.setSlug("auth-private");
    authorized.setName("授权私有图层");
    authorized.setServiceType("wms_wmts");
    authorized.setStyleVersion(1);
    authorized.setVisibility("private");
    authorized.setEnabled(true);

    ResolvedApiKey scopedKey = new ResolvedApiKey(1L, 0L, false, Set.of(), Set.of(10L));
    when(apiKeyService.verify("valid-key")).thenReturn(java.util.Optional.of(scopedKey));
    when(apiKeyService.resolveAuthorizedFolderIds(scopedKey)).thenReturn(Set.of(10L, 11L));
    when(apiKeyService.verify("invalid-key")).thenReturn(java.util.Optional.empty());
    when(layerMapper.selectList(any())).thenReturn(List.of(authorized));
    when(datasetMapper.selectByIds(Set.of(51L)))
        .thenReturn(List.of(readyDataset(51L, "vector", null)));
    when(folderService.resolveFolderNames(Set.of(11L))).thenReturn(java.util.Map.of(11L, "影像专题"));

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            folderService,
            apiKeyService,
            mock(MapnikStyleBuilder.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    List<GisLayerPublicView> views = service.listPublicLayers("valid-key", null, true);
    assertThat(views).hasSize(1);
    assertThat(views.getFirst().slug()).isEqualTo("auth-private");
    assertThat(views.getFirst().folderId()).isEqualTo(11L);
    assertThat(views.getFirst().folderName()).isEqualTo("影像专题");

    GisLayer publicLayer = new GisLayer();
    publicLayer.setId(502L);
    publicLayer.setTenantId(0L);
    publicLayer.setFolderId(null);
    publicLayer.setDatasetId(52L);
    publicLayer.setSlug("pub-default");
    publicLayer.setName("默认公开图层");
    publicLayer.setServiceType("wms_wmts");
    publicLayer.setStyleVersion(1);
    publicLayer.setVisibility("public");
    publicLayer.setEnabled(true);

    ResolvedApiKey emptyKey = new ResolvedApiKey(2L, 0L, false, Set.of(), Set.of(99L));
    when(apiKeyService.verify("empty-key")).thenReturn(java.util.Optional.of(emptyKey));
    when(apiKeyService.resolveAuthorizedFolderIds(emptyKey)).thenReturn(Set.of());
    when(layerMapper.selectList(any())).thenReturn(List.of(publicLayer));
    when(datasetMapper.selectByIds(Set.of(52L)))
        .thenReturn(List.of(readyDataset(52L, "vector", null)));
    List<GisLayerPublicView> emptyKeyViews = service.listPublicLayers("empty-key", null, true);
    assertThat(emptyKeyViews).hasSize(1);
    assertThat(emptyKeyViews.getFirst().slug()).isEqualTo("pub-default");

    assertThatThrownBy(() -> service.listPublicLayers("invalid-key", null, true))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.UNAUTHORIZED);
  }

  @Test
  void listsPreviewLayersIncludingPrivateAndStyleJson() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);

    GisLayer publicLayer = new GisLayer();
    publicLayer.setId(601L);
    publicLayer.setTenantId(0L);
    publicLayer.setFolderId(21L);
    publicLayer.setDatasetId(61L);
    publicLayer.setSlug("pub-imagery");
    publicLayer.setName("公开影像图层");
    publicLayer.setServiceType("wms_wmts");
    publicLayer.setServiceVersion("1.3.0");
    publicLayer.setStyleVersion(2);
    publicLayer.setStyleJson("{\"fillColor\":\"#3B82F6\"}");
    publicLayer.setVisibility("public");
    publicLayer.setMinZoom(0);
    publicLayer.setMaxZoom(18);
    publicLayer.setEnabled(true);

    GisLayer privateGeology = new GisLayer();
    privateGeology.setId(602L);
    privateGeology.setTenantId(0L);
    privateGeology.setFolderId(null);
    privateGeology.setDatasetId(62L);
    privateGeology.setSlug("priv-geology");
    privateGeology.setName("私有地质模型");
    privateGeology.setServiceType("geology_model");
    privateGeology.setServiceVersion("1.0");
    privateGeology.setStyleVersion(3);
    privateGeology.setStyleJson("{\"displayMode\":\"scheme\",\"schemeId\":1}");
    privateGeology.setVisibility("private");
    privateGeology.setMinZoom(0);
    privateGeology.setMaxZoom(20);
    privateGeology.setEnabled(true);

    GisDataset imageryDataset = readyDataset(61L, "imagery", "cog/61.tif");
    imageryDataset.setBbox(new Double[] {116.0, 39.0, 117.0, 40.0});
    GisDataset geoDataset = readyDataset(62L, "geology", "geology/62");
    geoDataset.setCenterLng(120.1);
    geoDataset.setCenterLat(30.2);
    geoDataset.setCenterAlt(15.0);

    when(layerMapper.selectList(any())).thenReturn(List.of(publicLayer, privateGeology));
    when(datasetMapper.selectByIds(Set.of(61L, 62L)))
        .thenReturn(List.of(imageryDataset, geoDataset));
    when(folderService.resolveFolderNames(Set.of(21L))).thenReturn(java.util.Map.of(21L, "基础影像"));
    when(folderService.resolveSubtreeFolderIds(21L, "layer")).thenReturn(List.of(21L, 22L));

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            folderService,
            mock(GisApiKeyService.class),
            mock(MapnikStyleBuilder.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    List<GisLayerPreviewView> views = service.listPreviewLayers(null, null, null, true);
    assertThat(views).hasSize(2);

    GisLayerPreviewView first = views.getFirst();
    assertThat(first.id()).isEqualTo(601L);
    assertThat(first.datasetId()).isEqualTo(61L);
    assertThat(first.category()).isEqualTo("imagery");
    assertThat(first.visibility()).isEqualTo("public");
    assertThat(first.enabled()).isTrue();
    assertThat(first.styleJson()).isEqualTo("{\"fillColor\":\"#3B82F6\"}");
    assertThat(first.serviceUrl()).isEqualTo("/tiles/pub-imagery/{z}/{x}/{y}.png?v=2");
    assertThat(first.supportedEngines()).containsExactly("openlayers", "cesium");
    assertThat(first.folderId()).isEqualTo(21L);
    assertThat(first.folderName()).isEqualTo("基础影像");

    GisLayerPreviewView second = views.get(1);
    assertThat(second.id()).isEqualTo(602L);
    assertThat(second.datasetId()).isEqualTo(62L);
    assertThat(second.category()).isEqualTo("geology");
    assertThat(second.visibility()).isEqualTo("private");
    assertThat(second.enabled()).isTrue();
    assertThat(second.styleJson()).isEqualTo("{\"displayMode\":\"scheme\",\"schemeId\":1}");
    assertThat(second.serviceUrl()).isEqualTo("/geology/602/manifest.json?v=3");
    assertThat(second.supportedEngines()).containsExactly("three", "cesium");
    assertThat(second.folderId()).isNull();
    assertThat(second.folderName()).isNull();

    // 验证按 folderId=0L（未分类）与指定目录过滤可正常调用
    when(layerMapper.selectList(any())).thenReturn(List.of(privateGeology));
    when(datasetMapper.selectByIds(Set.of(62L))).thenReturn(List.of(geoDataset));
    List<GisLayerPreviewView> uncategorized = service.listPreviewLayers(null, null, 0L, true);
    assertThat(uncategorized).hasSize(1);
    assertThat(uncategorized.getFirst().slug()).isEqualTo("priv-geology");

    when(layerMapper.selectList(any())).thenReturn(List.of(publicLayer));
    when(datasetMapper.selectByIds(Set.of(61L))).thenReturn(List.of(imageryDataset));
    List<GisLayerPreviewView> inFolder = service.listPreviewLayers(null, null, 21L, true);
    assertThat(inFolder).hasSize(1);
    assertThat(inFolder.getFirst().slug()).isEqualTo("pub-imagery");
    org.mockito.Mockito.verify(folderService).resolveSubtreeFolderIds(21L, "layer");
  }

  @Test
  void returnsApiKeyCatalogInTreeAndFlatModesWithPaginationLimit() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);
    GisApiKeyService apiKeyService = mock(GisApiKeyService.class);

    ResolvedApiKey key = new ResolvedApiKey(1L, 0L, true, Set.of(), Set.of());
    when(apiKeyService.verify("valid-key")).thenReturn(java.util.Optional.of(key));
    when(apiKeyService.verify("invalid-key")).thenReturn(java.util.Optional.empty());

    GisFolder root = new GisFolder();
    root.setId(10L);
    root.setParentId(null);
    root.setName("基础底图");
    root.setPath("/10/");
    root.setDepth(1);
    root.setSortOrder(1);

    GisFolder child = new GisFolder();
    child.setId(11L);
    child.setParentId(10L);
    child.setName("影像专题");
    child.setPath("/10/11/");
    child.setDepth(2);
    child.setSortOrder(1);

    GisFolder emptyFolder = new GisFolder();
    emptyFolder.setId(12L);
    emptyFolder.setParentId(null);
    emptyFolder.setName("空目录");
    emptyFolder.setPath("/12/");
    emptyFolder.setDepth(1);
    emptyFolder.setSortOrder(2);

    GisLayer inChild = new GisLayer();
    inChild.setId(701L);
    inChild.setTenantId(0L);
    inChild.setFolderId(11L);
    inChild.setDatasetId(71L);
    inChild.setSlug("img-child");
    inChild.setName("子目录影像");
    inChild.setServiceType("wms_wmts");
    inChild.setStyleVersion(1);
    inChild.setVisibility("private");
    inChild.setEnabled(true);

    GisLayer uncategorized = new GisLayer();
    uncategorized.setId(702L);
    uncategorized.setTenantId(0L);
    uncategorized.setFolderId(null);
    uncategorized.setDatasetId(72L);
    uncategorized.setSlug("root-dem");
    uncategorized.setName("未分类地形");
    uncategorized.setServiceType("terrain");
    uncategorized.setStyleVersion(2);
    uncategorized.setVisibility("public");
    uncategorized.setEnabled(true);

    when(datasetMapper.selectByIds(Set.of(71L, 72L)))
        .thenReturn(
            List.of(
                readyDataset(71L, "imagery", "cog/71.tif"),
                readyDataset(72L, "terrain", "terrain/72")));
    when(folderService.listFolders(0L, "layer")).thenReturn(List.of(root, child, emptyFolder));
    when(folderService.resolveFolderNames(Set.of(11L))).thenReturn(java.util.Map.of(11L, "影像专题"));

    when(layerMapper.selectPage(any(Page.class), any()))
        .thenAnswer(inv -> {
          Page<GisLayer> reqPage = inv.getArgument(0);
          Page<GisLayer> res = new Page<>(reqPage.getCurrent(), reqPage.getSize(), 65L);
          res.setRecords(List.of(inChild, uncategorized));
          return res;
        });

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            folderService,
            apiKeyService,
            mock(MapnikStyleBuilder.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    // tree 模式：超限 size=500 被收敛到 50，空目录被裁剪，未分类单独返回
    GisCatalogResponse tree =
        service.getApiKeyCatalog("valid-key", "tree", 1, 500, null, true, null, null);
    assertThat(tree.mode()).isEqualTo("tree");
    assertThat(tree.page()).isEqualTo(1L);
    assertThat(tree.size()).isEqualTo(50L);
    assertThat(tree.maxSize()).isEqualTo(50L);
    assertThat(tree.total()).isEqualTo(65L);
    assertThat(tree.hasMore()).isTrue();
    assertThat(tree.services()).isEmpty();
    assertThat(tree.uncategorizedServices()).hasSize(1);
    assertThat(tree.uncategorizedServices().getFirst().slug()).isEqualTo("root-dem");
    assertThat(tree.folders()).hasSize(1);
    GisCatalogFolderNodeView rootNode = tree.folders().getFirst();
    assertThat(rootNode.name()).isEqualTo("基础底图");
    assertThat(rootNode.services()).isEmpty();
    assertThat(rootNode.children()).hasSize(1);
    assertThat(rootNode.children().getFirst().services()).hasSize(1);
    assertThat(rootNode.children().getFirst().services().getFirst().slug()).isEqualTo("img-child");

    // flat 模式：page=0/size=0 回落默认值 1/20，仅返回 services 平铺列表
    GisCatalogResponse flat =
        service.getApiKeyCatalog("valid-key", "FLAT", 0, 0, null, true, "wms_wmts", "影像");
    assertThat(flat.mode()).isEqualTo("flat");
    assertThat(flat.page()).isEqualTo(1L);
    assertThat(flat.size()).isEqualTo(20L);
    assertThat(flat.maxSize()).isEqualTo(50L);
    assertThat(flat.hasMore()).isTrue();
    assertThat(flat.services()).hasSize(2);
    assertThat(flat.folders()).isEmpty();
    assertThat(flat.uncategorizedServices()).isEmpty();

    // 缺少 Key / 无效 Key / 非法 mode
    assertThatThrownBy(() -> service.getApiKeyCatalog(null, "tree", 1, 20, null, true, null, null))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.UNAUTHORIZED);
    assertThatThrownBy(
            () -> service.getApiKeyCatalog("invalid-key", "tree", 1, 20, null, true, null, null))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.UNAUTHORIZED);
    assertThatThrownBy(
            () -> service.getApiKeyCatalog("valid-key", "unknown", 1, 20, null, true, null, null))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void uploadsMarkerSvgAndPersistsMvtJsonStyleWithoutXml() throws Exception {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);

    GisDataset vectorDs = readyDataset(31L, "vector", null);
    vectorDs.setTableName("gis_data.layer_31");
    vectorDs.setSrid(4326);
    when(datasetMapper.selectById(31L)).thenReturn(vectorDs);
    when(layerMapper.selectCount(any())).thenReturn(0L);
    when(layerMapper.insert(any(GisLayer.class)))
        .thenAnswer(inv -> {
          GisLayer layer = inv.getArgument(0);
          layer.setId(layer.getServiceType().equals("wms_wmts") ? 301L : 302L);
          return 1;
        });

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            mock(GisFolderService.class),
            mock(GisApiKeyService.class),
            new MapnikStyleBuilder("gis-cog"),
            storageClient,
            new StorageProperties(),
            new ObjectMapper(),
            "");

    com.gis.console.entity.gis.dto.GisStyleConfig style =
        new com.gis.console.entity.gis.dto.GisStyleConfig(
            null,
            null,
            null,
            null,
            null,
            null,
            "single",
            new com.gis.console.entity.gis.dto.GisStyleConfig.PointStyle(
                "diamond", 10.0, "#EF4444", 0.9, "#FFFFFF", 1.5, 1.0, true),
            null,
            null,
            null,
            null,
            null,
            null);

    // 1. WMS/WMTS 应同步上传 styles/markers/diamond.svg 和 styles/layer_301_v1.xml
    service.create(
        new GisLayerSaveRequest(
            31L, "pois-wms", "POI WMS", "wms_wmts", null, "public", 0, 18, true, style));

    org.mockito.Mockito.verify(storageClient)
        .putObject(
            org.mockito.ArgumentMatchers.eq("gis-styles"),
            org.mockito.ArgumentMatchers.eq("styles/markers/diamond.svg"),
            any(),
            org.mockito.ArgumentMatchers.anyLong(),
            org.mockito.ArgumentMatchers.eq("image/svg+xml"));
    org.mockito.Mockito.verify(storageClient)
        .putObject(
            org.mockito.ArgumentMatchers.eq("gis-styles"),
            org.mockito.ArgumentMatchers.eq("styles/layer_301_v1.xml"),
            any(),
            org.mockito.ArgumentMatchers.anyLong(),
            org.mockito.ArgumentMatchers.eq("application/xml"));

    // 2. MVT 应仅持久化 styleJson，不写入 XML
    org.mockito.Mockito.clearInvocations(storageClient);
    service.create(
        new GisLayerSaveRequest(
            31L, "pois-mvt", "POI MVT", "mvt", null, "public", 0, 18, true, style));

    org.mockito.Mockito.verifyNoInteractions(storageClient);
    org.mockito.ArgumentCaptor<GisLayer> layerCaptor =
        org.mockito.ArgumentCaptor.forClass(GisLayer.class);
    org.mockito.Mockito.verify(layerMapper, org.mockito.Mockito.atLeastOnce())
        .updateById(layerCaptor.capture());
    assertThat(layerCaptor.getValue().getStyleJson()).contains("diamond");
  }

  @Test
  void buildsLegendsAndEnforcesPublicAndApiKeyAccess() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisApiKeyService apiKeyService = mock(GisApiKeyService.class);

    GisDataset vectorDs = readyDataset(41L, "vector", null);
    when(datasetMapper.selectById(41L)).thenReturn(vectorDs);

    GisLayer publicCatLayer = new GisLayer();
    publicCatLayer.setId(401L);
    publicCatLayer.setTenantId(0L);
    publicCatLayer.setDatasetId(41L);
    publicCatLayer.setSlug("landuse-cat");
    publicCatLayer.setName("用地分类");
    publicCatLayer.setServiceType("wms_wmts");
    publicCatLayer.setStyleVersion(2);
    publicCatLayer.setVisibility("public");
    publicCatLayer.setEnabled(true);
    publicCatLayer.setStyleJson(
        """
        {"renderMode":"categorized","categorized":{"field":"type","items":[{"value":"park","label":"公园","symbol":{"fillColor":"#22C55E","fillOpacity":0.6}}],"showOther":true,"otherLabel":"其他"}}
        """);

    GisLayer privateLayer = new GisLayer();
    privateLayer.setId(402L);
    privateLayer.setTenantId(0L);
    privateLayer.setDatasetId(41L);
    privateLayer.setSlug("secret-zones");
    privateLayer.setName("内部管控区");
    privateLayer.setServiceType("wms_wmts");
    privateLayer.setStyleVersion(1);
    privateLayer.setVisibility("private");
    privateLayer.setEnabled(true);

    when(layerMapper.selectById(401L)).thenReturn(publicCatLayer);
    when(layerMapper.selectOne(any()))
        .thenReturn(publicCatLayer)
        .thenReturn(privateLayer)
        .thenReturn(privateLayer);
    when(apiKeyService.verify("ok-key"))
        .thenReturn(
            java.util.Optional.of(new ResolvedApiKey(1L, 0L, false, Set.of(402L), Set.of())));
    when(apiKeyService.verify("bad-key")).thenReturn(java.util.Optional.empty());

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            mock(GisFolderService.class),
            apiKeyService,
            new MapnikStyleBuilder("gis-cog"),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    var adminLegend = service.getAdminLegend(401L);
    assertThat(adminLegend.renderMode()).isEqualTo("categorized");
    assertThat(adminLegend.field()).isEqualTo("type");
    assertThat(adminLegend.items()).hasSize(2);
    assertThat(adminLegend.items().getFirst().label()).isEqualTo("公园");

    var openLegend = service.getPublicLegend("landuse-cat", null);
    assertThat(openLegend.items()).hasSize(2);

    assertThatThrownBy(() -> service.getPublicLegend("secret-zones", null))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.FORBIDDEN);

    var authedLegend = service.getPublicLegend("secret-zones", "ok-key");
    assertThat(authedLegend.renderMode()).isEqualTo("single");
  }

  @Test
  void persistsAndValidatesWhiteModelStyleOn3dTilesLayer() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisDataset dataset = readyDataset(77L, "model_3d", "models/77/tileset.json");
    when(datasetMapper.selectById(77L)).thenReturn(dataset);
    GisLayer stored = new GisLayer();
    stored.setId(701L);
    stored.setTenantId(0L);
    stored.setDatasetId(77L);
    stored.setSlug("beijing-white-model");
    stored.setName("北京白模");
    stored.setServiceType("3dtiles");
    stored.setServiceVersion("1.0");
    stored.setStyleVersion(1);
    stored.setVisibility("public");
    stored.setMinZoom(0);
    stored.setMaxZoom(22);
    stored.setEnabled(true);
    when(layerMapper.selectById(701L)).thenReturn(stored);

    GisLayerServiceImpl service =
        new GisLayerServiceImpl(
            layerMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            mock(GisFolderService.class),
            mock(GisApiKeyService.class),
            mock(MapnikStyleBuilder.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            new ObjectMapper(),
            "");

    GisWhiteModelStyleConfig validStyle =
        new GisWhiteModelStyleConfig(
            "height_ramp",
            "#e2e8f0",
            "height",
            1.5,
            "viridis",
            false,
            List.of(
                new GisWhiteModelStyleConfig.HeightStop(0.0, "#440154"),
                new GisWhiteModelStyleConfig.HeightStop(50.0, "#21918c"),
                new GisWhiteModelStyleConfig.HeightStop(120.0, "#fde725")),
            "#cbd5e1",
            0.9);
    GisLayerAdminView updated =
        service.update(
            701L,
            new GisLayerSaveRequest(
                77L,
                "beijing-white-model",
                "北京白模",
                "3dtiles",
                "1.0",
                "public",
                0,
                22,
                true,
                null,
                null,
                null,
                validStyle));
    assertThat(updated.styleVersion()).isEqualTo(2);
    assertThat(updated.styleJson())
        .contains("\"colorMode\":\"height_ramp\"")
        .contains("\"heightField\":\"height\"")
        .contains("\"#440154\"")
        .contains("\"#FDE725\"");

    GisWhiteModelStyleConfig invalidStops =
        new GisWhiteModelStyleConfig(
            "height_ramp",
            "#E2E8F0",
            "height",
            1.0,
            "viridis",
            false,
            List.of(
                new GisWhiteModelStyleConfig.HeightStop(50.0, "#440154"),
                new GisWhiteModelStyleConfig.HeightStop(50.0, "#FDE725")),
            "#CBD5E1",
            1.0);
    assertThatThrownBy(() ->
            service.update(
                701L,
                new GisLayerSaveRequest(
                    77L,
                    "beijing-white-model",
                    "北京白模",
                    "3dtiles",
                    "1.0",
                    "public",
                    0,
                    22,
                    true,
                    null,
                    null,
                    null,
                    invalidStops)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    GisWhiteModelStyleConfig invalidColor =
        new GisWhiteModelStyleConfig(
            "solid", "not-a-color", null, 1.0, "viridis", false, List.of(), "#CBD5E1", 1.0);
    assertThatThrownBy(() ->
            service.update(
                701L,
                new GisLayerSaveRequest(
                    77L,
                    "beijing-white-model",
                    "北京白模",
                    "3dtiles",
                    "1.0",
                    "public",
                    0,
                    22,
                    true,
                    null,
                    null,
                    null,
                    invalidColor)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }
}
