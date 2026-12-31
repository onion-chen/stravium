package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisJob;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.entity.gis.vo.GisOverviewView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.service.gis.GisOverviewService;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 工作台概览聚合统计实现：单接口替代前端首页多次并发列表查询。 */
@Service
public class GisOverviewServiceImpl implements GisOverviewService {

  private static final List<String> CATEGORIES =
      List.of("vector", "imagery", "terrain", "model_3d", "gravity_field", "geology");
  private static final int RECENT_JOB_LIMIT = 5;

  private final GisDatasetMapper datasetMapper;
  private final GisJobMapper jobMapper;
  private final GisLayerMapper layerMapper;

  public GisOverviewServiceImpl(
      GisDatasetMapper datasetMapper, GisJobMapper jobMapper, GisLayerMapper layerMapper) {
    this.datasetMapper = datasetMapper;
    this.jobMapper = jobMapper;
    this.layerMapper = layerMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public GisOverviewView overview() {
    long datasetTotal = countDatasets(null);
    long datasetReady =
        countDatasets(new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getStatus, "ready"));
    long datasetProcessing =
        countDatasets(new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getStatus, "processing"));
    long datasetFailed =
        countDatasets(new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getStatus, "failed"));

    Map<String, Long> byCategory = new LinkedHashMap<>();
    for (String category : CATEGORIES) {
      byCategory.put(
          category,
          countDatasets(
              new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getCategory, category)));
    }

    long jobActive =
        safeCount(
            jobMapper.selectCount(
                new LambdaQueryWrapper<GisJob>().in(GisJob::getStatus, "pending", "running")));
    long jobFailed =
        safeCount(
            jobMapper.selectCount(
                new LambdaQueryWrapper<GisJob>().eq(GisJob::getStatus, "failed")));

    long layerTotal = safeCount(layerMapper.selectCount(null));
    long layerPublic =
        safeCount(
            layerMapper.selectCount(
                new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getVisibility, "public")));

    List<GisJob> recentJobEntities =
        jobMapper.selectList(
            new LambdaQueryWrapper<GisJob>()
                .orderByDesc(GisJob::getCreatedAt)
                .orderByDesc(GisJob::getId)
                .last("LIMIT " + RECENT_JOB_LIMIT));
    List<GisJobView> recentJobs =
        recentJobEntities == null
            ? List.of()
            : recentJobEntities.stream().map(GisOverviewServiceImpl::toJobView).toList();

    return new GisOverviewView(
        new GisOverviewView.DatasetStats(
            datasetTotal, datasetReady, datasetProcessing, datasetFailed, byCategory),
        new GisOverviewView.JobStats(jobActive, jobFailed),
        new GisOverviewView.LayerStats(layerTotal, layerPublic),
        recentJobs);
  }

  private long countDatasets(LambdaQueryWrapper<GisDataset> wrapper) {
    return safeCount(datasetMapper.selectCount(wrapper));
  }

  private static long safeCount(Long count) {
    return count == null ? 0L : count;
  }

  private static GisJobView toJobView(GisJob job) {
    return new GisJobView(
        job.getId(),
        job.getDatasetId(),
        job.getTaskName(),
        job.getJobType(),
        job.getQueue(),
        job.getOutputDir(),
        job.getParamsJson(),
        job.getStatus(),
        job.getProgress(),
        job.getWorkerId(),
        job.getLeaseUntil(),
        job.getRetryCount(),
        job.getErrorMessage(),
        job.getTraceId(),
        job.getIdempotencyKey(),
        job.getStartedAt(),
        job.getFinishedAt(),
        job.getCreatedAt(),
        job.getUpdatedAt());
  }
}
