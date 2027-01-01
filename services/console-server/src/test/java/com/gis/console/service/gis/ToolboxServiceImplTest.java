package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.gis.console.common.BizException;
import com.gis.console.config.ToolboxProperties;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisJob;
import com.gis.console.entity.gis.GisOutbox;
import com.gis.console.entity.gis.dto.ToolboxJobCreateRequest;
import com.gis.console.entity.gis.vo.ToolboxJobView;
import com.gis.console.entity.gis.vo.ToolboxToolView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisOutboxMapper;
import com.gis.console.mapper.gis.GisToolboxSettingMapper;
import com.gis.console.service.gis.impl.ToolboxServiceImpl;
import com.gis.console.service.gis.impl.ToolboxWorkspaceServiceImpl;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.Collectors;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import tools.jackson.databind.ObjectMapper;

/** {@link ToolboxServiceImpl} 单元测试。 */
class ToolboxServiceImplTest {

  @TempDir Path tempDir;

  @BeforeAll
  static void initMybatisPlusCache() {
    TableInfoHelper.initTableInfo(
        new MapperBuilderAssistant(new MybatisConfiguration(), ""), GisJob.class);
  }

  private GisJobMapper jobMapper;
  private GisOutboxMapper outboxMapper;
  private GisDatasetMapper datasetMapper;
  private ToolboxWorkspaceService workspaceService;
  private ToolboxServiceImpl service;

  @BeforeEach
  void setUp() {
    jobMapper = mock(GisJobMapper.class);
    outboxMapper = mock(GisOutboxMapper.class);
    datasetMapper = mock(GisDatasetMapper.class);
    GisToolboxSettingMapper settingMapper = mock(GisToolboxSettingMapper.class);
    when(settingMapper.selectOne(any())).thenReturn(null);

    ToolboxProperties properties = new ToolboxProperties();
    properties.setDefaultDataDir(tempDir.resolve("ws").toString());
    workspaceService = new ToolboxWorkspaceServiceImpl(settingMapper, properties);
    service =
        new ToolboxServiceImpl(
            jobMapper, outboxMapper, datasetMapper, workspaceService, new ObjectMapper());
  }

  @Test
  void shouldListAllSeventeenSinglePurposeToolsInSixGroups() {
    List<ToolboxToolView> tools = service.listTools();
    assertThat(tools).hasSize(17);
    Set<String> groups = tools.stream().map(ToolboxToolView::group).collect(Collectors.toSet());
    assertThat(groups)
        .containsExactlyInAnyOrder(
            "imagery", "terrain", "vector", "tiles3d", "postprocess", "common");

    ToolboxToolView imageryTiles =
        tools.stream()
            .filter(tool -> ToolboxCatalog.IMAGERY_TILES.equals(tool.toolType()))
            .findFirst()
            .orElseThrow();
    assertThat(imageryTiles.supportsMultiInput()).isTrue();
    assertThat(imageryTiles.defaultParams())
        .containsEntry("tileSrid", 3857)
        .containsEntry("nodataColor", "")
        .containsEntry("nodataTolerance", 5);

    assertThat(tools)
        .filteredOn(tool -> "common".equals(tool.group()))
        .extracting(ToolboxToolView::toolType)
        .containsExactlyInAnyOrder(
            ToolboxCatalog.REPROJECT, ToolboxCatalog.FORMAT_CONVERT, ToolboxCatalog.TILES_PACKAGE);

    assertThat(tools)
        .extracting(ToolboxToolView::toolType)
        .containsExactlyInAnyOrder(
            ToolboxCatalog.IMAGERY_TILES,
            ToolboxCatalog.TERRAIN_TILES,
            ToolboxCatalog.TERRAIN_MOSAIC,
            ToolboxCatalog.DEM_CONTOUR,
            ToolboxCatalog.VECTOR_TILES,
            ToolboxCatalog.VECTOR_SIMPLIFY,
            ToolboxCatalog.REPROJECT,
            ToolboxCatalog.FORMAT_CONVERT,
            ToolboxCatalog.WHITE_MODEL_3DTILES,
            ToolboxCatalog.MODEL_TO_3DTILES,
            ToolboxCatalog.MODEL_CONVERT,
            ToolboxCatalog.POINTCLOUD_3DTILES,
            ToolboxCatalog.OSGB_3DTILES,
            ToolboxCatalog.TILES3D_TRANSFORM,
            ToolboxCatalog.TILES3D_MERGE,
            ToolboxCatalog.TILES3D_COMPRESS,
            ToolboxCatalog.TILES_PACKAGE);
  }

  @Test
  void shouldRejectDeprecatedCompositeTools() {
    for (String deprecated :
        List.of(
            "toolbox_imagery_process",
            "toolbox_3dtiles_process",
            "toolbox_format_reproject",
            "toolbox_imagery_mosaic",
            "toolbox_imagery_clip",
            "toolbox_imagery_nodata")) {
      assertThatThrownBy(() ->
              service.submitJob(
                  new ToolboxJobCreateRequest(
                      deprecated,
                      null,
                      "workspace",
                      "inputs/a.tif",
                      null,
                      null,
                      null,
                      false,
                      Map.of())))
          .isInstanceOf(BizException.class)
          .hasMessageContaining("不支持的工具类型");
    }
    // 历史工具箱任务类型仍可被识别，确保可查询/取消/重试
    assertThat(ToolboxCatalog.isToolboxJobType("toolbox_imagery_process")).isTrue();
    assertThat(ToolboxCatalog.isToolboxJobType("toolbox_imagery_mosaic")).isTrue();
  }

  @Test
  void shouldSupportMultiRasterNodataColorAndTileSridForImageryTiles() throws Exception {
    Path dataDir = workspaceService.currentDataDir();
    Files.writeString(dataDir.resolve("inputs/a.tif"), "a");
    Files.writeString(dataDir.resolve("inputs/b.tif"), "b");
    stubJobInsert(105L);

    ToolboxJobView multi =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.IMAGERY_TILES,
                "多幅影像切片",
                "workspace",
                null,
                List.of("inputs/a.tif", "inputs/b.tif"),
                null,
                null,
                false,
                Map.of(
                    "tileSrid", 4326,
                    "nodataColor", "#000000",
                    "nodataTolerance", 8)));
    assertThat(multi.outputDir()).startsWith("outputs/imagery/");
    assertThat(multi.paramsJson())
        .contains("\"inputPaths\":[\"inputs/a.tif\",\"inputs/b.tif\"]")
        .contains("\"tileSrid\":4326")
        .contains("\"nodataColor\":\"#000000\"")
        .contains("\"nodataTolerance\":8");

    ToolboxJobView defaults =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.IMAGERY_TILES,
                "默认参数切片",
                "workspace",
                "inputs/a.tif",
                null,
                null,
                null,
                false,
                Map.of("nodataColor", "#ffffff")));
    assertThat(defaults.paramsJson())
        .contains("\"tileSrid\":3857")
        .contains("\"nodataColor\":\"#FFFFFF\"")
        .contains("\"nodataTolerance\":5");

    AtomicReference<GisDataset> savedDerived = new AtomicReference<>();
    doAnswer(
            inv -> {
              GisDataset d = inv.getArgument(0);
              d.setId(77L);
              savedDerived.set(d);
              return 1;
            })
        .when(datasetMapper)
        .insert(any(GisDataset.class));
    service.submitJob(
        new ToolboxJobCreateRequest(
            ToolboxCatalog.IMAGERY_TILES,
            "登记4326影像切片",
            "workspace",
            "inputs/a.tif",
            null,
            null,
            null,
            true,
            Map.of("tileSrid", "EPSG:4326")));
    assertThat(savedDerived.get()).isNotNull();
    assertThat(savedDerived.get().getSrid()).isEqualTo(4326);

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.IMAGERY_TILES,
                    "非法坐标系",
                    "workspace",
                    "inputs/a.tif",
                    null,
                    null,
                    null,
                    false,
                    Map.of("tileSrid", 4490))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("3857 或 4326");

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.IMAGERY_TILES,
                    "非法颜色",
                    "workspace",
                    "inputs/a.tif",
                    null,
                    null,
                    null,
                    false,
                    Map.of("nodataColor", "black"))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("十六进制颜色");

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.IMAGERY_TILES,
                    "短颜色",
                    "workspace",
                    "inputs/a.tif",
                    null,
                    null,
                    null,
                    false,
                    Map.of("nodataColor", "#000"))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("十六进制颜色");
  }

  @Test
  void shouldValidateOptionalSourceSridForImageryTiles() throws Exception {
    Path dataDir = workspaceService.currentDataDir();
    Files.writeString(dataDir.resolve("inputs/a.tif"), "a");
    stubJobInsert(106L);

    ToolboxJobView withInt =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.IMAGERY_TILES,
                "指定4547",
                "workspace",
                "inputs/a.tif",
                null,
                null,
                null,
                false,
                Map.of("sourceSrid", 4547)));
    assertThat(withInt.paramsJson()).contains("\"sourceSrid\":4547");

    ToolboxJobView withPrefix =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.IMAGERY_TILES,
                "指定前缀",
                "workspace",
                "inputs/a.tif",
                null,
                null,
                null,
                false,
                Map.of("sourceSrid", "epsg:4490")));
    assertThat(withPrefix.paramsJson()).contains("\"sourceSrid\":4490");

    ToolboxJobView withBlank =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.IMAGERY_TILES,
                "留空不传",
                "workspace",
                "inputs/a.tif",
                null,
                null,
                null,
                false,
                Map.of("sourceSrid", "  ")));
    assertThat(withBlank.paramsJson()).doesNotContain("sourceSrid");

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.IMAGERY_TILES,
                    "越界",
                    "workspace",
                    "inputs/a.tif",
                    null,
                    null,
                    null,
                    false,
                    Map.of("sourceSrid", 99))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("2000–100000");

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.IMAGERY_TILES,
                    "非法文本",
                    "workspace",
                    "inputs/a.tif",
                    null,
                    null,
                    null,
                    false,
                    Map.of("sourceSrid", "abc"))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("2000–100000");
  }

  @Test
  void shouldValidateSplitToolsParams() throws Exception {
    Path dataDir = workspaceService.currentDataDir();
    Files.writeString(dataDir.resolve("inputs/a.tif"), "a");
    Files.writeString(dataDir.resolve("inputs/b.tif"), "b");
    Files.writeString(dataDir.resolve("inputs/dem.tif"), "dem");
    Files.writeString(dataDir.resolve("inputs/roads.geojson"), "{}");
    Files.writeString(dataDir.resolve("inputs/model.obj"), "o");
    Files.writeString(dataDir.resolve("inputs/t1.json"), "{}");
    Files.writeString(dataDir.resolve("inputs/t2.json"), "{}");
    stubJobInsert(500L);

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.TERRAIN_MOSAIC,
                        "地形镶嵌",
                        "workspace",
                        null,
                        List.of("inputs/a.tif", "inputs/b.tif"),
                        null,
                        null,
                        false,
                        Map.of("resampling", "cubic", "nodata", -9999.0)))
                .outputDir())
        .startsWith("outputs/terrain/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.DEM_CONTOUR,
                        "等高线",
                        "workspace",
                        "inputs/dem.tif",
                        null,
                        null,
                        null,
                        false,
                        Map.of(
                            "interval", 25, "elevationField", "elev", "outputFormat", "geojson")))
                .outputDir())
        .startsWith("outputs/vector/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.VECTOR_SIMPLIFY,
                        "抽稀",
                        "workspace",
                        "inputs/roads.geojson",
                        null,
                        null,
                        null,
                        false,
                        Map.of("tolerance", 0.001, "preserveTopology", true)))
                .outputDir())
        .startsWith("outputs/vector/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.FORMAT_CONVERT,
                        "格式转换",
                        "workspace",
                        "inputs/roads.geojson",
                        null,
                        null,
                        null,
                        false,
                        Map.of("dataKind", "vector", "targetFormat", "shp", "encoding", "GBK")))
                .outputDir())
        .startsWith("outputs/vector/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.MODEL_CONVERT,
                        "模型转换",
                        "workspace",
                        "inputs/model.obj",
                        null,
                        null,
                        null,
                        false,
                        Map.of("targetFormat", "glb", "upAxis", "Z", "scale", 2.0)))
                .outputDir())
        .startsWith("outputs/tiles3d/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.TILES3D_MERGE,
                        "3D Tiles 合并",
                        "workspace",
                        null,
                        List.of("inputs/t1.json", "inputs/t2.json"),
                        null,
                        null,
                        false,
                        Map.of("geometricError", 32)))
                .outputDir())
        .startsWith("outputs/postprocess/");

    assertThat(
            service
                .submitJob(
                    new ToolboxJobCreateRequest(
                        ToolboxCatalog.TILES3D_COMPRESS,
                        "3D Tiles 压缩",
                        "workspace",
                        "inputs/t1.json",
                        null,
                        null,
                        null,
                        false,
                        Map.of("draco", true, "textureFormat", "ktx2", "upgradeTo11", true)))
                .outputDir())
        .startsWith("outputs/postprocess/");
  }

  @Test
  void shouldInjectTargetCrsNameAndSetDerivedSridForReproject() {
    GisDataset src = new GisDataset();
    src.setId(12L);
    src.setTenantId(0L);
    src.setCategory("imagery");
    src.setStatus("ready");
    src.setSrid(4326);
    when(datasetMapper.selectById(12L)).thenReturn(src);

    AtomicReference<GisDataset> savedDerived = new AtomicReference<>();
    doAnswer(
            inv -> {
              GisDataset d = inv.getArgument(0);
              d.setId(99L);
              savedDerived.set(d);
              return 1;
            })
        .when(datasetMapper)
        .insert(any(GisDataset.class));
    stubJobInsert(600L);

    ToolboxJobView view =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.REPROJECT,
                "重投影测试",
                "dataset",
                null,
                null,
                12L,
                null,
                true,
                Map.of("targetSrid", 4490)));

    assertThat(view.outputDir()).startsWith("outputs/imagery/");
    assertThat(view.paramsJson()).contains("\"targetCrsName\":");
    assertThat(view.paramsJson()).contains("CGCS2000");
    assertThat(savedDerived.get()).isNotNull();
    assertThat(savedDerived.get().getSrid()).isEqualTo(4490);
    assertThat(savedDerived.get().getCategory()).isEqualTo("imagery");
  }

  @Test
  void shouldSubmitWorkspaceWhiteModelJobAndEnqueueOutbox() throws Exception {
    Path dataDir = workspaceService.currentDataDir();
    Files.writeString(dataDir.resolve("inputs/buildings.geojson"), "{}");
    stubJobInsert(101L);

    ToolboxJobView view =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.WHITE_MODEL_3DTILES,
                "测试白模",
                "workspace",
                "inputs/buildings.geojson",
                null,
                null,
                null,
                false,
                Map.of("heightField", "elevation", "defaultHeight", 12)));

    assertThat(view.id()).isEqualTo(101L);
    assertThat(view.queue()).isEqualTo("heavy");
    assertThat(view.outputDir()).startsWith("outputs/tiles3d/").endsWith("_101");
    assertThat(Files.isDirectory(dataDir.resolve(view.outputDir()))).isTrue();
    assertThat(view.paramsJson()).contains("\"heightField\":\"elevation\"");
    assertThat(view.paramsJson()).contains("\"inputPaths\":[\"inputs/buildings.geojson\"]");

    ArgumentCaptor<GisOutbox> outboxCaptor = ArgumentCaptor.forClass(GisOutbox.class);
    verify(outboxMapper).insert(outboxCaptor.capture());
    assertThat(outboxCaptor.getValue().getQueueName()).isEqualTo("gis.jobs.heavy");
  }

  @Test
  void shouldCreateDerivedDatasetWhenRegisterAsDatasetEnabled() {
    GisDataset src = new GisDataset();
    src.setId(7L);
    src.setTenantId(0L);
    src.setCategory("vector");
    src.setStatus("ready");
    src.setSrid(4326);
    when(datasetMapper.selectById(7L)).thenReturn(src);
    doAnswer(
            inv -> {
              GisDataset d = inv.getArgument(0);
              d.setId(88L);
              return 1;
            })
        .when(datasetMapper)
        .insert(any(GisDataset.class));
    stubJobInsert(202L);

    ToolboxJobView view =
        service.submitJob(
            new ToolboxJobCreateRequest(
                ToolboxCatalog.VECTOR_TILES,
                "道路矢量切片",
                "dataset",
                null,
                null,
                7L,
                "roads_mvt",
                true,
                Map.of("minZoom", 2, "maxZoom", 12, "outputPackage", "mbtiles")));

    assertThat(view.datasetId()).isEqualTo(88L);
    assertThat(view.outputDir()).isEqualTo("outputs/vector/roads_mvt");
    assertThat(view.paramsJson()).contains("\"targetDatasetId\":88");
  }

  @Test
  void shouldRejectInvalidParamsAndCategoryMismatch() {
    GisDataset imagery = new GisDataset();
    imagery.setId(9L);
    imagery.setCategory("imagery");
    imagery.setStatus("ready");
    when(datasetMapper.selectById(9L)).thenReturn(imagery);

    assertThatThrownBy(() ->
            service.submitJob(
                new ToolboxJobCreateRequest(
                    ToolboxCatalog.WHITE_MODEL_3DTILES,
                    null,
                    "dataset",
                    null,
                    null,
                    9L,
                    null,
                    false,
                    Map.of("heightField", "h"))))
        .isInstanceOf(BizException.class)
        .hasMessageContaining("数据集类型与当前工具不匹配");
  }

  @Test
  @SuppressWarnings("unchecked")
  void shouldRetryFailedToolboxJobAndCancelRunningJob() {
    GisJob failed = new GisJob();
    failed.setId(300L);
    failed.setJobType(ToolboxCatalog.TERRAIN_TILES);
    failed.setQueue("heavy");
    failed.setStatus("failed");
    failed.setRetryCount(3);
    failed.setErrorMessage("old error");
    when(jobMapper.selectById(300L)).thenReturn(failed);

    ToolboxJobView retried = service.retryJob(300L);
    assertThat(retried.status()).isEqualTo("pending");
    assertThat(failed.getRetryCount()).isZero();
    assertThat(failed.getErrorMessage()).isNull();
    verify(jobMapper).update(isNull(), any(LambdaUpdateWrapper.class));
    verify(outboxMapper).insert(any(GisOutbox.class));

    ToolboxJobView canceled = service.cancelJob(300L);
    assertThat(canceled.status()).isEqualTo("canceled");
  }

  private void stubJobInsert(long id) {
    doAnswer(
            inv -> {
              GisJob job = inv.getArgument(0);
              job.setId(id);
              return 1;
            })
        .when(jobMapper)
        .insert(any(GisJob.class));
    when(jobMapper.updateById(any(GisJob.class))).thenReturn(1);
    when(outboxMapper.insert(any(GisOutbox.class))).thenReturn(1);
  }
}
