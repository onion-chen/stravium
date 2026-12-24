package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.ArgumentMatchers.notNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.gis.console.entity.gis.GisJob;
import com.gis.console.entity.gis.vo.GisOverviewView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class GisOverviewServiceImplTest {

  @Test
  void aggregatesFiveCategoriesJobAndLayerStatsAndRecentJobs() {
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisJobMapper jobMapper = mock(GisJobMapper.class);
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);

    when(datasetMapper.selectCount(isNull())).thenReturn(14L);
    when(datasetMapper.selectCount(notNull())).thenReturn(10L, 3L, 1L, 4L, 3L, 2L, 2L, 1L, 2L);
    when(jobMapper.selectCount(notNull())).thenReturn(2L, 1L);
    when(layerMapper.selectCount(isNull())).thenReturn(5L);
    when(layerMapper.selectCount(notNull())).thenReturn(3L);

    GisJob job = new GisJob();
    job.setId(99L);
    job.setDatasetId(12L);
    job.setJobType("ingest_gravity_field");
    job.setQueue("heavy");
    job.setParamsJson("{}");
    job.setStatus("running");
    job.setProgress(45);
    job.setRetryCount(0);
    job.setTraceId("trace-overview-1");
    job.setCreatedAt(OffsetDateTime.parse("2026-12-22T10:00:00Z"));
    when(jobMapper.selectList(any())).thenReturn(List.of(job));

    GisOverviewServiceImpl service =
        new GisOverviewServiceImpl(datasetMapper, jobMapper, layerMapper);

    GisOverviewView view = service.overview();

    assertThat(view.datasets().total()).isEqualTo(14L);
    assertThat(view.datasets().ready()).isEqualTo(10L);
    assertThat(view.datasets().processing()).isEqualTo(3L);
    assertThat(view.datasets().failed()).isEqualTo(1L);
    assertThat(view.datasets().byCategory())
        .containsExactly(
            Map.entry("vector", 4L),
            Map.entry("imagery", 3L),
            Map.entry("terrain", 2L),
            Map.entry("model_3d", 2L),
            Map.entry("gravity_field", 1L),
            Map.entry("geology", 2L));
    assertThat(view.jobs().active()).isEqualTo(2L);
    assertThat(view.jobs().failed()).isEqualTo(1L);
    assertThat(view.layers().total()).isEqualTo(5L);
    assertThat(view.layers().publicCount()).isEqualTo(3L);
    assertThat(view.recentJobs()).hasSize(1);
    assertThat(view.recentJobs().getFirst().id()).isEqualTo(99L);
    assertThat(view.recentJobs().getFirst().jobType()).isEqualTo("ingest_gravity_field");
  }
}
