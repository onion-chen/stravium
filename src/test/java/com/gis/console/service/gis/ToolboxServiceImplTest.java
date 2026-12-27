package com.gis.console.service.gis;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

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
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import tools.jackson.databind.ObjectMapper;

/** {@link ToolboxServiceImpl} 单元测试。 */
class ToolboxServiceImplTest {

  @TempDir Path tempDir;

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
  void shouldListAllElevenTools() {
    List<ToolboxToolView> tools = service.listTools();
    assertThat(tools).hasSize(11);
    assertThat(tools)
        .extracting(ToolboxToolView::toolType)
        .contains(
            ToolboxCatalog.WHITE_MODEL_3DTILES,
            ToolboxCatalog.MODEL_TO_3DTILES,
            ToolboxCatalog.POINTCLOUD_3DTILES,
            ToolboxCatalog.OSGB_3DTILES,
            ToolboxCatalog.TILES3D_TRANSFORM,
            ToolboxCatalog.TILES3D_PROCESS,
            ToolboxCatalog.TILES_PACKAGE,
            ToolboxCatalog.IMAGERY_PROCESS,
            ToolboxCatalog.TERRAIN_TILES,
            ToolboxCatalog.VECTOR_TILES,
            ToolboxCatalog.FORMAT_REPROJECT);
  }

  @Test
  void shouldSubmitWorkspaceWhiteModelJobAndEnqueueOutbox() throws Exception {
    Path dataDir = workspaceService.currentDataDir();
    Files.writeString(dataDir.resolve("inputs/buildings.geojson"), "{}");

    doAnswer(
            inv -> {
              GisJob job = inv.getArgument(0);
              job.setId(101L);
              return 1;
            })
        .when(jobMapper)
        .insert(any(GisJob.class));
    when(jobMapper.updateById(any(GisJob.class))).thenReturn(1);
    when(outboxMapper.insert(any(GisOutbox.class))).thenReturn(1);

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
    doAnswer(
            inv -> {
              GisJob job = inv.getArgument(0);
              job.setId(202L);
              return 1;
            })
        .when(jobMapper)
        .insert(any(GisJob.class));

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
  void shouldRetryFailedToolboxJobAndCancelRunningJob() {
    GisJob failed = new GisJob();
    failed.setId(300L);
    failed.setJobType(ToolboxCatalog.TERRAIN_TILES);
    failed.setQueue("heavy");
    failed.setStatus("failed");
    when(jobMapper.selectById(300L)).thenReturn(failed);

    ToolboxJobView retried = service.retryJob(300L);
    assertThat(retried.status()).isEqualTo("pending");
    verify(outboxMapper).insert(any(GisOutbox.class));

    ToolboxJobView canceled = service.cancelJob(300L);
    assertThat(canceled.status()).isEqualTo("canceled");
  }
}
