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
import com.gis.console.entity.gis.vo.GisDatasetDownloadUrlResponse;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.service.gis.GisDatasetService;
import com.gis.console.service.gis.GisFolderService;
import com.gis.console.service.gis.GisJobService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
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

  @Test
  void resolveDownloadUrlReturnsPresignedUrlInS3Mode() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);
    GisDataset dataset = new GisDataset();
    dataset.setId(7L);
    dataset.setName("中国_市");
    dataset.setCategory("vector");
    dataset.setRawKey("raw/vector/abc123.geojson");
    dataset.setFileSizeBytes(4096L);
    when(datasetMapper.selectById(7L)).thenReturn(dataset);
    when(storageClient.supportsPresign()).thenReturn(true);
    when(storageClient.presignGetUrl(
            Mockito.eq("gis-raw"),
            Mockito.eq("raw/vector/abc123.geojson"),
            Mockito.contains("filename*=UTF-8''"),
            Mockito.eq(Duration.ofMinutes(15))))
        .thenReturn("http://127.0.0.1:9000/gis-raw/raw/vector/abc123.geojson?sig=ok");

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            storageClient,
            new StorageProperties());

    GisDatasetDownloadUrlResponse resp = service.resolveDownloadUrl(7L, "raw");
    assertThat(resp.mode()).isEqualTo("presigned");
    assertThat(resp.filename()).isEqualTo("中国_市.geojson");
    assertThat(resp.expiresInSeconds()).isEqualTo(900L);
    assertThat(resp.fileSizeBytes()).isEqualTo(4096L);
    assertThat(resp.downloadUrl()).contains("sig=ok");
  }

  @Test
  void resolveDownloadUrlDoesNotDuplicateExtensionAndReturnsProxyInLocalMode() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);
    GisDataset dataset = new GisDataset();
    dataset.setId(8L);
    dataset.setName("roads.geojson");
    dataset.setCategory("vector");
    dataset.setRawKey("raw/vector/def456.geojson");
    dataset.setFileSizeBytes(1024L);
    when(datasetMapper.selectById(8L)).thenReturn(dataset);
    when(storageClient.supportsPresign()).thenReturn(false);

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            storageClient,
            new StorageProperties());

    GisDatasetDownloadUrlResponse resp = service.resolveDownloadUrl(8L, null);
    assertThat(resp.mode()).isEqualTo("proxy");
    assertThat(resp.filename()).isEqualTo("roads.geojson");
    assertThat(resp.expiresInSeconds()).isEqualTo(0L);
    assertThat(resp.downloadUrl()).isEqualTo("/api/v1/admin/datasets/8/download?type=raw");
  }

  @Test
  void resolveDownloadUrlSupportsSingleFileArtifactAndRejectsDirectoryOrTileset() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);
    when(storageClient.supportsPresign()).thenReturn(false);

    GisDataset cog = new GisDataset();
    cog.setId(9L);
    cog.setName("影像图");
    cog.setCategory("imagery");
    cog.setArtifactKey("cog/9.tif");
    when(datasetMapper.selectById(9L)).thenReturn(cog);

    GisDataset tiles3d = new GisDataset();
    tiles3d.setId(10L);
    tiles3d.setName("城市三维");
    tiles3d.setCategory("model_3d");
    tiles3d.setArtifactKey("models/10/tileset.json");
    when(datasetMapper.selectById(10L)).thenReturn(tiles3d);

    GisDataset dirArtifact = new GisDataset();
    dirArtifact.setId(11L);
    dirArtifact.setName("地形瓦片");
    dirArtifact.setCategory("terrain");
    dirArtifact.setArtifactKey("terrain/11");
    when(datasetMapper.selectById(11L)).thenReturn(dirArtifact);

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            storageClient,
            new StorageProperties());

    GisDatasetDownloadUrlResponse cogResp = service.resolveDownloadUrl(9L, "artifact");
    assertThat(cogResp.filename()).isEqualTo("影像图.tif");
    assertThat(cogResp.downloadUrl()).isEqualTo("/api/v1/admin/datasets/9/download?type=artifact");

    assertThatThrownBy(() -> service.resolveDownloadUrl(10L, "artifact"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(() -> service.resolveDownloadUrl(11L, "artifact"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void resolveDownloadUrlValidatesTypeAndDatasetExistence() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisDataset existing = new GisDataset();
    existing.setId(12L);
    existing.setName("测试数据");
    existing.setCategory("vector");
    existing.setRawKey("raw/vector/test.gpkg");
    when(datasetMapper.selectById(12L)).thenReturn(existing);
    when(datasetMapper.selectById(999L)).thenReturn(null);

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            mock(ObjectStorageClient.class),
            new StorageProperties());

    assertThatThrownBy(() -> service.resolveDownloadUrl(999L, "raw"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.NOT_FOUND);

    assertThatThrownBy(() -> service.resolveDownloadUrl(12L, "invalid"))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void openDownloadStreamReturnsObjectStreamAndMetadata() throws IOException {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    ObjectStorageClient storageClient = mock(ObjectStorageClient.class);
    GisDataset dataset = new GisDataset();
    dataset.setId(13L);
    dataset.setName("行政区");
    dataset.setCategory("vector");
    dataset.setRawKey("raw/vector/admin.geojson");
    dataset.setFileSizeBytes(12L);
    when(datasetMapper.selectById(13L)).thenReturn(dataset);
    InputStream data = new ByteArrayInputStream("{\"a\":1}".getBytes(StandardCharsets.UTF_8));
    when(storageClient.getObject("gis-raw", "raw/vector/admin.geojson")).thenReturn(data);

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            storageClient,
            new StorageProperties());

    GisDatasetService.DatasetDownloadStream stream = service.openDownloadStream(13L, "raw");
    assertThat(stream.filename()).isEqualTo("行政区.geojson");
    assertThat(stream.contentLength()).isEqualTo(12L);
    assertThat(stream.inputStream()).isSameAs(data);
    verify(storageClient).getObject("gis-raw", "raw/vector/admin.geojson");
  }

  @Test
  void getFieldStatsReturnsNumericBreaksAndDistinctValues() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    com.gis.console.mapper.gis.GisVectorStatsMapper statsMapper =
        mock(com.gis.console.mapper.gis.GisVectorStatsMapper.class);

    GisDataset vector = new GisDataset();
    vector.setId(21L);
    vector.setCategory("vector");
    vector.setStatus("ready");
    vector.setTableName("gis_data.layer_21");
    when(datasetMapper.selectById(21L)).thenReturn(vector);
    when(statsMapper.findColumnDataType("layer_21", "pop")).thenReturn("double precision");
    when(statsMapper.selectFieldSummary("gis_data.layer_21", "pop"))
        .thenReturn(new com.gis.console.mapper.gis.GisVectorStatsMapper.FieldSummaryRow(10, 1, 9));
    when(statsMapper.selectNumericStats(
            org.mockito.ArgumentMatchers.eq("gis_data.layer_21"),
            org.mockito.ArgumentMatchers.eq("pop"),
            any()))
        .thenReturn(
            new com.gis.console.mapper.gis.GisVectorStatsMapper.NumericStatsRow(
                0.0, 100.0, 50.0, "{0,20,40,60,100}"));

    when(statsMapper.findColumnDataType("layer_21", "kind")).thenReturn("character varying");
    when(statsMapper.selectFieldSummary("gis_data.layer_21", "kind"))
        .thenReturn(new com.gis.console.mapper.gis.GisVectorStatsMapper.FieldSummaryRow(10, 0, 3));
    when(statsMapper.selectDistinctValues("gis_data.layer_21", "kind", 2))
        .thenReturn(
            java.util.List.of(
                new com.gis.console.mapper.gis.GisVectorStatsMapper.DistinctValueRow("公园", 6),
                new com.gis.console.mapper.gis.GisVectorStatsMapper.DistinctValueRow("水域", 3)));

    GisDatasetServiceImpl service =
        new GisDatasetServiceImpl(
            datasetMapper,
            mock(GisJobService.class),
            mock(GisFolderService.class),
            mock(ObjectStorageClient.class),
            new StorageProperties(),
            statsMapper);

    var numStats = service.getFieldStats(21L, "pop", "auto", 4, 20);
    assertThat(numStats.dataType()).isEqualTo("number");
    assertThat(numStats.equalIntervalBreaks()).containsExactly(0.0, 25.0, 50.0, 75.0, 100.0);
    assertThat(numStats.quantileBreaks()).containsExactly(0.0, 20.0, 40.0, 60.0, 100.0);

    var strStats = service.getFieldStats(21L, "kind", "auto", 5, 2);
    assertThat(strStats.dataType()).isEqualTo("string");
    assertThat(strStats.truncated()).isTrue();
    assertThat(strStats.distinctValues()).hasSize(2);
    assertThat(strStats.distinctValues().getFirst().value()).isEqualTo("公园");

    assertThatThrownBy(() -> service.getFieldStats(21L, "bad-col;", "auto", 5, 20))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(() -> service.getFieldStats(21L, "missing_col", "auto", 5, 20))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }
}
