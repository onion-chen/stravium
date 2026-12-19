package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.TraceId;
import com.onion.codelab.common.page.PageQuery;
import com.onion.codelab.common.page.PageUtils;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.GisJob;
import com.onion.codelab.entity.admin.GisOutbox;
import com.onion.codelab.entity.admin.dto.GisJobCreateRequest;
import com.onion.codelab.entity.admin.vo.GisJobView;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.mapper.admin.GisDatasetMapper;
import com.onion.codelab.mapper.admin.GisJobMapper;
import com.onion.codelab.mapper.admin.GisOutboxMapper;
import com.onion.codelab.service.admin.GisJobAdminService;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** GIS 异步任务编排实现：校验任务类型白名单、自动路由 light/heavy 队列，并在同一事务内写入 {@code gis_jobs} 与 {@code gis_outbox}。 */
@Service
public class GisJobAdminServiceImpl implements GisJobAdminService {

  /** 允许的任务类型白名单。 */
  private static final Set<String> ALLOWED_JOB_TYPES =
      Set.of("probe", "ingest_vector", "build_cog", "clip", "buffer");

  static final String QUEUE_LIGHT = "light";
  static final String QUEUE_HEAVY = "heavy";
  static final String MQ_QUEUE_LIGHT = "gis.jobs.light";
  static final String MQ_QUEUE_HEAVY = "gis.jobs.heavy";

  private final GisJobMapper jobMapper;
  private final GisOutboxMapper outboxMapper;
  private final GisDatasetMapper datasetMapper;
  private final ObjectMapper objectMapper;

  public GisJobAdminServiceImpl(
      GisJobMapper jobMapper,
      GisOutboxMapper outboxMapper,
      GisDatasetMapper datasetMapper,
      ObjectMapper objectMapper) {
    this.jobMapper = jobMapper;
    this.outboxMapper = outboxMapper;
    this.datasetMapper = datasetMapper;
    this.objectMapper = objectMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisJobView> list(
      int page, int size, String status, String queue, Long datasetId) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisJob> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(status != null && !status.isBlank(), GisJob::getStatus, status);
    wrapper.eq(queue != null && !queue.isBlank(), GisJob::getQueue, queue);
    wrapper.eq(datasetId != null, GisJob::getDatasetId, datasetId);
    wrapper.orderByDesc(GisJob::getId);
    IPage<GisJob> result = jobMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, GisJobAdminServiceImpl::toView);
  }

  @Override
  @Transactional(readOnly = true)
  public GisJobView get(Long id) {
    GisJob job = jobMapper.selectById(id);
    if (job == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "任务不存在");
    }
    return toView(job);
  }

  @Override
  @Transactional
  public GisJobView submit(GisJobCreateRequest request) {
    String jobType = request.jobType().trim();
    if (!ALLOWED_JOB_TYPES.contains(jobType)) {
      throw new BizException(ErrorCode.VALIDATION, "不支持的任务类型: " + jobType);
    }
    GisDataset dataset = datasetMapper.selectById(request.datasetId());
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "关联数据集不存在");
    }
    String queue = routeQueue(jobType);
    String traceId = TraceId.current();

    GisJob job = new GisJob();
    job.setTenantId(dataset.getTenantId() == null ? 0L : dataset.getTenantId());
    job.setDatasetId(dataset.getId());
    job.setJobType(jobType);
    job.setQueue(queue);
    job.setParamsJson(serializeParams(request.params()));
    job.setStatus("pending");
    job.setProgress(0);
    job.setRetryCount(0);
    job.setTraceId(traceId);
    jobMapper.insert(job);

    enqueueOutbox(job);
    GisJob saved = jobMapper.selectById(job.getId());
    return toView(saved == null ? job : saved);
  }

  @Override
  @Transactional
  public GisJobView retry(Long id) {
    GisJob job = jobMapper.selectById(id);
    if (job == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "任务不存在");
    }
    if (!"failed".equals(job.getStatus()) && !"canceled".equals(job.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅失败或已取消的任务允许重试");
    }
    job.setStatus("pending");
    job.setProgress(0);
    job.setErrorMessage(null);
    job.setWorkerId(null);
    job.setLeaseUntil(null);
    job.setTraceId(TraceId.current());
    jobMapper.updateById(job);
    enqueueOutbox(job);
    return toView(job);
  }

  @Override
  @Transactional
  public GisJobView cancel(Long id) {
    GisJob job = jobMapper.selectById(id);
    if (job == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "任务不存在");
    }
    if (!"pending".equals(job.getStatus()) && !"running".equals(job.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅待执行或运行中的任务允许取消");
    }
    job.setStatus("canceled");
    jobMapper.updateById(job);
    return toView(job);
  }

  /** 任务队列路由：probe 走轻量池，其余处理任务走重型池。 */
  static String routeQueue(String jobType) {
    return "probe".equals(jobType) ? QUEUE_LIGHT : QUEUE_HEAVY;
  }

  static String toMqQueueName(String queue) {
    return QUEUE_LIGHT.equals(queue) ? MQ_QUEUE_LIGHT : MQ_QUEUE_HEAVY;
  }

  private void enqueueOutbox(GisJob job) {
    Map<String, Object> payload = new LinkedHashMap<>();
    payload.put("jobId", job.getId());
    payload.put("datasetId", job.getDatasetId());
    payload.put("jobType", job.getJobType());
    payload.put("traceId", job.getTraceId());

    GisOutbox outbox = new GisOutbox();
    outbox.setQueueName(toMqQueueName(job.getQueue()));
    outbox.setPayloadJson(writeJson(payload));
    outbox.setTraceId(job.getTraceId());
    outbox.setStatus("pending");
    outbox.setRetryCount(0);
    outboxMapper.insert(outbox);
  }

  private String serializeParams(Map<String, Object> params) {
    if (params == null || params.isEmpty()) {
      return "{}";
    }
    return writeJson(params);
  }

  private String writeJson(Object value) {
    try {
      return objectMapper.writeValueAsString(value);
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, "任务参数序列化失败");
    }
  }

  private static GisJobView toView(GisJob job) {
    return new GisJobView(
        job.getId(),
        job.getDatasetId(),
        job.getJobType(),
        job.getQueue(),
        job.getParamsJson(),
        job.getStatus(),
        job.getProgress(),
        job.getWorkerId(),
        job.getLeaseUntil(),
        job.getRetryCount(),
        job.getErrorMessage(),
        job.getTraceId(),
        job.getCreatedAt(),
        job.getUpdatedAt());
  }
}
