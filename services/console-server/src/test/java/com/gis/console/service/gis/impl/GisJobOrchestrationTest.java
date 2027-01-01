package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.TraceId;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisGeologyScheme;
import com.gis.console.entity.gis.GisJob;
import com.gis.console.entity.gis.GisOutbox;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisOutboxMapper;
import java.util.Map;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.slf4j.MDC;
import tools.jackson.databind.ObjectMapper;

class GisJobOrchestrationTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    TableInfoHelper.initTableInfo(
        new MapperBuilderAssistant(new MybatisConfiguration(), ""), GisJob.class);
  }

  @AfterEach
  void clearMdc() {
    MDC.clear();
  }

  @Test
  void routesProbeToLightAndTerrainOr3dTilesToHeavyWithOutboxAndTraceId() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset dataset = new GisDataset();
    dataset.setId(88L);
    dataset.setTenantId(0L);
    dataset.setName("测试地形");
    when(datasetMapper.selectById(88L)).thenReturn(dataset);
    when(jobMapper.insert(any(GisJob.class)))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId(1024L);
          return 1;
        });

    MDC.put(TraceId.MDC_KEY, "trace-xyz-123");
    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            outboxMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    GisJobView heavy =
        service.submit(new GisJobCreateRequest(88L, "build_terrain", Map.of("maxZoom", 14)));
    assertThat(heavy.queue()).isEqualTo("heavy");
    assertThat(heavy.taskName()).isEqualTo("测试地形 · 地形切片");
    assertThat(heavy.traceId()).isEqualTo("trace-xyz-123");

    ArgumentCaptor<GisOutbox> outboxCaptor = ArgumentCaptor.forClass(GisOutbox.class);
    verify(outboxMapper).insert(outboxCaptor.capture());
    GisOutbox outbox = outboxCaptor.getValue();
    assertThat(outbox.getQueueName()).isEqualTo("gis.jobs.heavy");
    assertThat(outbox.getTraceId()).isEqualTo("trace-xyz-123");
    assertThat(outbox.getPayloadJson())
        .contains("\"jobId\":1024")
        .contains("\"datasetId\":88")
        .contains("\"jobType\":\"build_terrain\"")
        .contains("\"traceId\":\"trace-xyz-123\"");

    assertThat(GisJobServiceImpl.routeQueue("probe")).isEqualTo("light");
    assertThat(GisJobServiceImpl.routeQueue("package_3dtiles")).isEqualTo("heavy");
    assertThat(GisJobServiceImpl.toMqQueueName("light")).isEqualTo("gis.jobs.light");
  }

  @Test
  void rejectsUnsupportedJobType() {
    GisJobServiceImpl service =
        new GisJobServiceImpl(
            mock(GisJobMapper.class),
            mock(GisOutboxMapper.class),
            mock(GisDatasetMapper.class),
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());
    assertThatThrownBy(() -> service.submit(new GisJobCreateRequest(1L, "exec_shell", Map.of())))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void acceptsThreeModelAndGravityFieldJobsOnHeavyQueue() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset dataset = new GisDataset();
    dataset.setId(99L);
    dataset.setTenantId(0L);
    when(datasetMapper.selectById(99L)).thenReturn(dataset);
    when(jobMapper.insert(any(GisJob.class)))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId("ingest_three_model".equals(job.getJobType()) ? 2001L : 2002L);
          return 1;
        });

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            outboxMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    GisJobView threeJob =
        service.submit(new GisJobCreateRequest(99L, "ingest_three_model", Map.of()));
    GisJobView gravityJob =
        service.submit(new GisJobCreateRequest(99L, "ingest_gravity_field", Map.of()));

    assertThat(threeJob.queue()).isEqualTo("heavy");
    assertThat(gravityJob.queue()).isEqualTo("heavy");

    ArgumentCaptor<GisOutbox> outboxCaptor = ArgumentCaptor.forClass(GisOutbox.class);
    verify(outboxMapper, org.mockito.Mockito.times(2)).insert(outboxCaptor.capture());
    assertThat(outboxCaptor.getAllValues())
        .extracting(GisOutbox::getQueueName)
        .containsExactly("gis.jobs.heavy", "gis.jobs.heavy");
    assertThat(outboxCaptor.getAllValues().get(0).getPayloadJson())
        .contains("\"jobId\":2001")
        .contains("\"jobType\":\"ingest_three_model\"");
    assertThat(outboxCaptor.getAllValues().get(1).getPayloadJson())
        .contains("\"jobId\":2002")
        .contains("\"jobType\":\"ingest_gravity_field\"");
  }

  @Test
  void acceptsPreTiledIngestJobsOnHeavyQueue() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset dataset = new GisDataset();
    dataset.setId(108L);
    dataset.setTenantId(0L);
    when(datasetMapper.selectById(108L)).thenReturn(dataset);
    when(jobMapper.insert(any(GisJob.class)))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId("ingest_imagery_tiles".equals(job.getJobType()) ? 3001L : 3002L);
          return 1;
        });

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            outboxMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    GisJobView imageryTiles =
        service.submit(new GisJobCreateRequest(108L, "ingest_imagery_tiles", Map.of()));
    GisJobView terrainTiles =
        service.submit(new GisJobCreateRequest(108L, "ingest_terrain_tiles", Map.of()));

    assertThat(imageryTiles.queue()).isEqualTo("heavy");
    assertThat(terrainTiles.queue()).isEqualTo("heavy");

    ArgumentCaptor<GisOutbox> outboxCaptor = ArgumentCaptor.forClass(GisOutbox.class);
    verify(outboxMapper, org.mockito.Mockito.times(2)).insert(outboxCaptor.capture());
    assertThat(outboxCaptor.getAllValues())
        .extracting(GisOutbox::getQueueName)
        .containsExactly("gis.jobs.heavy", "gis.jobs.heavy");
  }

  @Test
  void reprojectJobUsesStandardCrsNameForDerivedDatasetAndParams() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);

    GisDataset source = new GisDataset();
    source.setId(55L);
    source.setTenantId(0L);
    source.setName("城市道路");
    source.setCategory("vector");
    source.setRawKey("raw/vector/roads.zip");
    source.setSrid(4326);
    source.setStatus("ready");
    when(datasetMapper.selectById(55L)).thenReturn(source);

    ArgumentCaptor<GisDataset> derivedCaptor = ArgumentCaptor.forClass(GisDataset.class);
    when(datasetMapper.insert(derivedCaptor.capture()))
        .thenAnswer(inv -> {
          GisDataset derived = inv.getArgument(0);
          derived.setId(56L);
          return 1;
        });

    ArgumentCaptor<GisJob> jobCaptor = ArgumentCaptor.forClass(GisJob.class);
    when(jobMapper.insert(jobCaptor.capture()))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId(4001L);
          return 1;
        });

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            outboxMapper,
            datasetMapper,
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    service.submit(new GisJobCreateRequest(55L, "reproject", Map.of("targetSrid", 4547)));

    assertThat(derivedCaptor.getValue().getName())
        .isEqualTo("城市道路（CGCS2000 / 高斯-克吕格 3度带（中央子午线 114°E，无带号） EPSG:4547）");
    assertThat(jobCaptor.getValue().getParamsJson())
        .contains("\"targetSrid\":4547")
        .contains("\"targetCrsName\":\"CGCS2000 / 高斯-克吕格 3度带（中央子午线 114°E，无带号） (EPSG:4547)\"");
  }

  @Test
  void acceptsBuildGeologyModelJobOnHeavyQueueAndValidatesCategoryAndParams() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisGeologySchemeMapper schemeMapper = mock(GisGeologySchemeMapper.class);

    GisDataset geo = new GisDataset();
    geo.setId(201L);
    geo.setTenantId(0L);
    geo.setCategory("geology");
    geo.setRawKey("raw/geology/boreholes.zip");
    geo.setStatus("ready");
    when(datasetMapper.selectById(201L)).thenReturn(geo);

    GisDataset vec = new GisDataset();
    vec.setId(202L);
    vec.setCategory("vector");
    vec.setRawKey("raw/vector/roads.zip");
    when(datasetMapper.selectById(202L)).thenReturn(vec);

    when(schemeMapper.selectById(1L)).thenReturn(new GisGeologyScheme());

    ArgumentCaptor<GisJob> jobCaptor = ArgumentCaptor.forClass(GisJob.class);
    when(jobMapper.insert(jobCaptor.capture()))
        .thenAnswer(inv -> {
          GisJob job = inv.getArgument(0);
          job.setId(5001L);
          return 1;
        });

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper, outboxMapper, datasetMapper, schemeMapper, new ObjectMapper());

    GisJobView submitted =
        service.submit(
            new GisJobCreateRequest(
                201L,
                "build_geology_model",
                Map.of(
                    "srid",
                    4326,
                    "interpolation",
                    "rbf",
                    "gridSize",
                    120,
                    "bufferRatio",
                    0.15,
                    "schemeId",
                    1L)));

    assertThat(submitted.queue()).isEqualTo("heavy");
    assertThat(jobCaptor.getValue().getParamsJson())
        .contains("\"srid\":4326")
        .contains("\"interpolation\":\"rbf\"")
        .contains("\"gridSize\":120")
        .contains("\"bufferRatio\":0.15")
        .contains("\"schemeId\":1");

    assertThatThrownBy(() ->
            service.submit(
                new GisJobCreateRequest(202L, "build_geology_model", Map.of("srid", 4326))))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    assertThatThrownBy(
            () -> service.submit(new GisJobCreateRequest(201L, "build_geology_model", Map.of())))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void listAllowsNullJobTypeFilter() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    when(jobMapper.selectPage(any(), any())).thenReturn(new Page<>(1, 10));

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            mock(GisOutboxMapper.class),
            mock(GisDatasetMapper.class),
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    assertThat(service.list(1, 10, null, null, null, null, null).list()).isEmpty();
    assertThat(service.list(1, 10, null, null, null, " reproject ", null).list()).isEmpty();
  }

  @Test
  void listSupportsKeywordSearchByNameAndId() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    when(jobMapper.selectPage(any(), any())).thenReturn(new Page<>(1, 10));

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            mock(GisOutboxMapper.class),
            mock(GisDatasetMapper.class),
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    assertThat(service.list(1, 10, null, null, null, null, "   ").list()).isEmpty();
    assertThat(service.list(1, 10, null, null, null, null, "中国_100%").list()).isEmpty();
    assertThat(service.list(1, 10, null, null, null, null, "#173").list()).isEmpty();
    assertThat(service.list(1, 10, null, null, null, null, "173").list()).isEmpty();
  }

  @Test
  @SuppressWarnings("unchecked")
  void retryResetsRetryCountAndClearsErrorViaUpdateWrapper() {
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisOutboxMapper outboxMapper = mock(GisOutboxMapper.class);
    GisJob failed = new GisJob();
    failed.setId(2L);
    failed.setDatasetId(2L);
    failed.setJobType("ingest_vector");
    failed.setQueue("heavy");
    failed.setStatus("failed");
    failed.setProgress(50);
    failed.setRetryCount(3);
    failed.setErrorMessage("old error");
    when(jobMapper.selectById(2L)).thenReturn(failed);

    GisJobServiceImpl service =
        new GisJobServiceImpl(
            jobMapper,
            outboxMapper,
            mock(GisDatasetMapper.class),
            mock(GisGeologySchemeMapper.class),
            new ObjectMapper());

    GisJobView retried = service.retry(2L);
    assertThat(retried.status()).isEqualTo("pending");
    assertThat(retried.progress()).isZero();
    assertThat(retried.retryCount()).isZero();
    assertThat(retried.errorMessage()).isNull();
    verify(jobMapper).update(isNull(), any(LambdaUpdateWrapper.class));
    verify(outboxMapper).insert(any(GisOutbox.class));
  }
}
