package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.service.gis.GisFolderService;
import com.gis.console.service.gis.GisJobService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.assertj.core.groups.Tuple;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.Mockito;

class GisDatasetServiceImplTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    TableInfoHelper.initTableInfo(
        new MapperBuilderAssistant(new MybatisConfiguration(), ""), GisDataset.class);
  }

  @Test
  void mapsAllAssetCategoriesAndModelExtensionsToDefaultJobTypes() {
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("vector", "raw/vector/a.geojson"))
        .isEqualTo("ingest_vector");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("imagery", "raw/imagery/a.tif"))
        .isEqualTo("build_cog");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("imagery", "raw/imagery/tiles.zip"))
        .isEqualTo("ingest_imagery_tiles");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("imagery", "raw/imagery/TILES.ZIP"))
        .isEqualTo("ingest_imagery_tiles");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("terrain", "raw/terrain/dem.tif"))
        .isEqualTo("build_terrain");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("terrain", "raw/terrain/qm.zip"))
        .isEqualTo("ingest_terrain_tiles");
    assertThat(
            GisDatasetServiceImpl.defaultJobTypeForCategory("model_3d", "raw/model_3d/drone.glb"))
        .isEqualTo("ingest_three_model");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("model_3d", "raw/model_3d/mesh.OBJ"))
        .isEqualTo("ingest_three_model");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("model_3d", "raw/model_3d/city.zip"))
        .isEqualTo("package_3dtiles");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("gravity_field", "raw/gravity/g.nc"))
        .isEqualTo("ingest_gravity_field");
    assertThat(GisDatasetServiceImpl.defaultJobTypeForCategory("geology", "raw/geology/bh.zip"))
        .isEqualTo("probe");

    assertThatThrownBy(() ->
            GisDatasetServiceImpl.defaultJobTypeForCategory(
                "three_model", "raw/three_model/drone.glb"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(() -> GisDatasetServiceImpl.defaultJobTypeForCategory("unknown", "a.bin"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void createDatasetAutoSubmitsCorrespondingJob() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisJobService jobService = mock(GisJobService.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);

    when(datasetMapper.insert(any(GisDataset.class)))
        .thenAnswer(inv -> {
          GisDataset dataset = inv.getArgument(0);
          dataset.setId(42L);
          return 1;
        });
    when(datasetMapper.selectById(42L))
        .thenAnswer(inv -> {
          GisDataset dataset = new GisDataset();
          dataset.setId(42L);
          dataset.setName("河流水系");
          dataset.setCategory("vector");
          dataset.setRawKey("raw/vector/demo.geojson");
          dataset.setStatus("processing");
          return dataset;
        });

    GisFolderService folderService = mock(GisFolderService.class);
    when(folderService.resolveFolderNames(any())).thenReturn(java.util.Map.of());
    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper, jobService, folderService, storageClient, new StorageProperties());

    GisDatasetView created =
        service.create(new GisDatasetCreateRequest("河流水系", "vector", "raw/vector/demo.geojson"));
    assertThat(created.crsName()).isNull();

    ArgumentCaptor<GisJobCreateRequest> jobCaptor =
        ArgumentCaptor.forClass(GisJobCreateRequest.class);
    verify(jobService).submit(jobCaptor.capture());
    assertThat(jobCaptor.getValue().datasetId()).isEqualTo(42L);
    assertThat(jobCaptor.getValue().jobType()).isEqualTo("ingest_vector");
    assertThat(jobCaptor.getValue().params()).isEmpty();
  }

  @Test
  void createModel3dAndGravityDatasetsAutoDispatchJobsByExtension() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisJobService jobService = mock(GisJobService.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);

    when(datasetMapper.insert(any(GisDataset.class)))
        .thenAnswer(inv -> {
          GisDataset dataset = inv.getArgument(0);
          if ("gravity_field".equals(dataset.getCategory())) {
            dataset.setId(103L);
          } else if (dataset.getRawKey().endsWith(".glb")) {
            dataset.setId(101L);
          } else {
            dataset.setId(102L);
          }
          return 1;
        });
    when(datasetMapper.selectById(101L))
        .thenAnswer(inv -> {
          GisDataset dataset = new GisDataset();
          dataset.setId(101L);
          dataset.setName("无人机模型");
          dataset.setCategory("model_3d");
          dataset.setRawKey("raw/model_3d/drone.glb");
          dataset.setStatus("processing");
          return dataset;
        });
    when(datasetMapper.selectById(102L))
        .thenAnswer(inv -> {
          GisDataset dataset = new GisDataset();
          dataset.setId(102L);
          dataset.setName("城市三维瓦片包");
          dataset.setCategory("model_3d");
          dataset.setRawKey("raw/model_3d/city.zip");
          dataset.setStatus("processing");
          return dataset;
        });
    when(datasetMapper.selectById(103L))
        .thenAnswer(inv -> {
          GisDataset dataset = new GisDataset();
          dataset.setId(103L);
          dataset.setName("GRACE 重力数据");
          dataset.setCategory("gravity_field");
          dataset.setRawKey("raw/gravity_field/grace.nc");
          dataset.setStatus("processing");
          return dataset;
        });

    GisFolderService folderService = mock(GisFolderService.class);
    when(folderService.resolveFolderNames(any())).thenReturn(java.util.Map.of());
    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper, jobService, folderService, storageClient, new StorageProperties());

    service.create(new GisDatasetCreateRequest("无人机模型", "model_3d", "raw/model_3d/drone.glb"));
    service.create(new GisDatasetCreateRequest("城市三维瓦片包", "model_3d", "raw/model_3d/city.zip"));
    service.create(
        new GisDatasetCreateRequest("GRACE 重力数据", "gravity_field", "raw/gravity_field/grace.nc"));

    ArgumentCaptor<GisJobCreateRequest> jobCaptor =
        ArgumentCaptor.forClass(GisJobCreateRequest.class);
    verify(jobService, org.mockito.Mockito.times(3)).submit(jobCaptor.capture());
    assertThat(jobCaptor.getAllValues())
        .extracting(GisJobCreateRequest::datasetId, GisJobCreateRequest::jobType)
        .containsExactly(
            Tuple.tuple(101L, "ingest_three_model"),
            Tuple.tuple(102L, "package_3dtiles"),
            Tuple.tuple(103L, "ingest_gravity_field"));
  }

  @Test
  void batchMoveValidatesTargetFolderAndUpdatesDatasets() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);
    when(folderService.validateFolderId(5L, "dataset")).thenReturn(5L);
    when(datasetMapper.update(Mockito.isNull(), any())).thenReturn(2);
    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            folderService,
            mock(ObjectStorageClient.class),
            new StorageProperties());

    int moved = service.batchMove(new GisBatchMoveFolderRequest(java.util.List.of(1L, 2L), 5L));
    assertThat(moved).isEqualTo(2);
    verify(folderService).validateFolderId(5L, "dataset");
    verify(datasetMapper).update(Mockito.isNull(), any());
  }
}
