package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.SqlLikeUtils;
import com.gis.console.common.TraceId;
import com.gis.console.common.page.PageQuery;
import com.gis.console.common.page.PageUtils;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisJob;
import com.gis.console.entity.gis.GisOutbox;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisOutboxMapper;
import com.gis.console.service.gis.CrsCatalog;
import com.gis.console.service.gis.GisJobService;
import java.time.OffsetDateTime;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** GIS 异步任务编排实现：校验算子白名单、自动路由 light/heavy 队列，并同事务写入 gis_jobs + gis_outbox。 */
@Service
public class GisJobServiceImpl implements GisJobService {

  private static final Set<String> ALLOWED_JOB_TYPES =
      Set.of(
          "probe",
          "ingest_vector",
          "build_cog",
          "build_imagery_tiles",
          "ingest_imagery_tiles",
          "build_terrain",
          "ingest_terrain_tiles",
          "package_3dtiles",
          "extrude_3dtiles",
          "convert_model_3d",
          "ingest_three_model",
          "ingest_gravity_field",
          "build_geology_model",
          "reproject",
          "simplify",
          "contour",
          "clip",
          "buffer");

  private static final Set<String> IMAGERY_TILE_FORMATS = Set.of("png", "webp", "jpg");
  private static final Set<String> MODEL_TARGET_FORMATS = Set.of("glb", "gltf", "obj", "3dtiles");
  private static final Set<String> GEOLOGY_INTERPOLATIONS = Set.of("kriging", "rbf", "idw");

  private static final Map<String, String> JOB_TYPE_LABELS =
      Map.ofEntries(
          Map.entry("probe", "元数据探测"),
          Map.entry("ingest_vector", "矢量入库"),
          Map.entry("build_cog", "栅格影像优化"),
          Map.entry("build_imagery_tiles", "影像瓦片切片"),
          Map.entry("ingest_imagery_tiles", "预切片影像入库"),
          Map.entry("build_terrain", "地形切片"),
          Map.entry("ingest_terrain_tiles", "预切片地形入库"),
          Map.entry("package_3dtiles", "打包 3D Tiles"),
          Map.entry("extrude_3dtiles", "矢量挤出白模"),
          Map.entry("convert_model_3d", "三维模型转换"),
          Map.entry("ingest_three_model", "单体模型入库"),
          Map.entry("ingest_gravity_field", "重力数据入库"),
          Map.entry("build_geology_model", "三维地质建模"),
          Map.entry("reproject", "坐标系重投影"),
          Map.entry("simplify", "矢量抽稀简化"),
          Map.entry("contour", "提取等高线"),
          Map.entry("clip", "空间裁剪"),
          Map.entry("buffer", "缓冲区分析"));

  private static final java.util.regex.Pattern FIELD_NAME_PATTERN =
      java.util.regex.Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");

  static final String QUEUE_LIGHT = "light";
  static final String QUEUE_HEAVY = "heavy";
  static final String MQ_QUEUE_LIGHT = "gis.jobs.light";
  static final String MQ_QUEUE_HEAVY = "gis.jobs.heavy";

  private final GisJobMapper jobMapper;
  private final GisOutboxMapper outboxMapper;
  private final GisDatasetMapper datasetMapper;
  private final GisGeologySchemeMapper geologySchemeMapper;
  private final ObjectMapper objectMapper;

  public GisJobServiceImpl(
      GisJobMapper jobMapper,
      GisOutboxMapper outboxMapper,
      GisDatasetMapper datasetMapper,
      GisGeologySchemeMapper geologySchemeMapper,
      ObjectMapper objectMapper) {
    this.jobMapper = jobMapper;
    this.outboxMapper = outboxMapper;
    this.datasetMapper = datasetMapper;
    this.geologySchemeMapper = geologySchemeMapper;
    this.objectMapper = objectMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisJobView> list(
      int page,
      int size,
      String status,
      String queue,
      Long datasetId,
      String jobType,
      String keyword) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisJob> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(status != null && !status.isBlank(), GisJob::getStatus, status);
    wrapper.eq(queue != null && !queue.isBlank(), GisJob::getQueue, queue);
    wrapper.eq(datasetId != null, GisJob::getDatasetId, datasetId);
    if (jobType != null && !jobType.isBlank()) {
      wrapper.eq(GisJob::getJobType, jobType.trim());
    }
    if (keyword != null && !keyword.isBlank()) {
      String trimmed = keyword.trim();
      String pattern = "%" + SqlLikeUtils.escape(trimmed) + "%";
      Long parsedId = parseJobIdKeyword(trimmed);
      wrapper.and(w -> {
        w.apply("task_name ILIKE {0} ESCAPE '\\'", pattern)
            .or()
            .apply(
                "EXISTS (SELECT 1 FROM gis_core.gis_datasets d"
                    + " WHERE d.id = gis_core.gis_jobs.dataset_id"
                    + " AND d.name ILIKE {0} ESCAPE '\\')",
                pattern);
        if (parsedId != null) {
          w.or().eq(GisJob::getId, parsedId);
        }
      });
    }
    wrapper.orderByDesc(GisJob::getId);
    IPage<GisJob> result = jobMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, GisJobServiceImpl::toView);
  }

  private static Long parseJobIdKeyword(String keyword) {
    String candidate = keyword.startsWith("#") ? keyword.substring(1).trim() : keyword;
    if (candidate.isEmpty()) {
      return null;
    }
    for (int i = 0; i < candidate.length(); i++) {
      if (!Character.isDigit(candidate.charAt(i))) {
        return null;
      }
    }
    try {
      long id = Long.parseLong(candidate);
      return id > 0 ? id : null;
    } catch (NumberFormatException ex) {
      return null;
    }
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
    Map<String, Object> jobParams =
        request.params() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(request.params());

    Long jobDatasetId = dataset.getId();
    if ("extrude_3dtiles".equals(jobType)) {
      jobDatasetId = prepareExtrude3dTilesJob(dataset, jobParams);
    } else if ("build_imagery_tiles".equals(jobType)) {
      jobDatasetId = prepareImageryTilesJob(dataset, jobParams);
    } else if ("convert_model_3d".equals(jobType)) {
      jobDatasetId = prepareConvertModel3dJob(dataset, jobParams);
    } else if ("reproject".equals(jobType)) {
      jobDatasetId = prepareReprojectJob(dataset, jobParams);
    } else if ("simplify".equals(jobType)) {
      jobDatasetId = prepareSimplifyJob(dataset, jobParams);
    } else if ("contour".equals(jobType)) {
      jobDatasetId = prepareContourJob(dataset, jobParams);
    } else if ("build_geology_model".equals(jobType)) {
      jobDatasetId = prepareBuildGeologyModelJob(dataset, jobParams);
    }

    GisJob job = new GisJob();
    job.setTenantId(dataset.getTenantId() == null ? 0L : dataset.getTenantId());
    job.setDatasetId(jobDatasetId);
    job.setTaskName(buildDefaultTaskName(dataset.getName(), jobType));
    job.setJobType(jobType);
    job.setQueue(queue);
    job.setParamsJson(serializeParams(jobParams));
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
    String traceId = TraceId.current();
    job.setStatus("pending");
    job.setProgress(0);
    job.setRetryCount(0);
    job.setErrorMessage(null);
    job.setWorkerId(null);
    job.setLeaseUntil(null);
    job.setStartedAt(null);
    job.setFinishedAt(null);
    job.setTraceId(traceId);
    jobMapper.update(
        null,
        new LambdaUpdateWrapper<GisJob>()
            .eq(GisJob::getId, id)
            .set(GisJob::getStatus, "pending")
            .set(GisJob::getProgress, 0)
            .set(GisJob::getRetryCount, 0)
            .set(GisJob::getErrorMessage, null)
            .set(GisJob::getWorkerId, null)
            .set(GisJob::getLeaseUntil, null)
            .set(GisJob::getStartedAt, null)
            .set(GisJob::getFinishedAt, null)
            .set(GisJob::getTraceId, traceId));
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
    job.setFinishedAt(OffsetDateTime.now());
    jobMapper.updateById(job);
    return toView(job);
  }

  static String routeQueue(String jobType) {
    return "probe".equals(jobType) ? QUEUE_LIGHT : QUEUE_HEAVY;
  }

  /**
   * 校验矢量白模生成参数并自动创建派生 model_3d 数据集记录。
   *
   * <p>派生数据集的 {@code sourceDatasetId} 指向源矢量数据集；任务参数中会注入 {@code sourceDatasetId} 与 {@code
   * targetDatasetId}，便于计算面直接读取源矢量表 {@code gis_data.layer_{sourceDatasetId}} 并回写 3D Tiles 产物。
   */
  private Long prepareExtrude3dTilesJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"vector".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "白模生成仅支持 vector 矢量数据集");
    }
    if (!"ready".equals(source.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的矢量数据集支持生成白模");
    }
    Object rawHeightField = jobParams.get("heightField");
    if (!(rawHeightField instanceof String heightField)
        || !FIELD_NAME_PATTERN.matcher(heightField.trim()).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "heightField 必须为合法属性字段名");
    }
    String safeHeightField = heightField.trim();
    jobParams.put("heightField", safeHeightField);

    Object rawBaseField = jobParams.get("baseHeightField");
    if (rawBaseField instanceof String baseField && !baseField.isBlank()) {
      if (!FIELD_NAME_PATTERN.matcher(baseField.trim()).matches()) {
        throw new BizException(ErrorCode.VALIDATION, "baseHeightField 必须为合法属性字段名");
      }
      jobParams.put("baseHeightField", baseField.trim());
    }

    String outputName =
        jobParams.get("outputName") instanceof String name && !name.isBlank()
            ? name.trim()
            : source.getName() + "（白模）";
    if (outputName.length() > 160) {
      outputName = outputName.substring(0, 160);
    }

    GisDataset derived = new GisDataset();
    derived.setTenantId(source.getTenantId() == null ? 0L : source.getTenantId());
    derived.setSourceDatasetId(source.getId());
    derived.setName(outputName);
    derived.setCategory("model_3d");
    derived.setRawKey(source.getRawKey());
    derived.setSrid(4326);
    derived.setBbox(source.getBbox());
    derived.setStatus("processing");
    datasetMapper.insert(derived);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.putIfAbsent("heightScale", 1.0);
    jobParams.putIfAbsent("defaultHeight", 10.0);
    jobParams.putIfAbsent("color", "#E2E8F0");
    return derived.getId();
  }

  /** 校验影像瓦片切片参数并创建派生 imagery 数据集记录。 */
  private Long prepareImageryTilesJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"imagery".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "栅格切片仅支持 imagery 栅格数据集");
    }
    if (!"ready".equals(source.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的栅格数据集支持生成切片");
    }
    int minZoom = toIntParam(jobParams.get("minZoom"), 0, 0, 22, "minZoom");
    int maxZoom = toIntParam(jobParams.get("maxZoom"), 14, 0, 22, "maxZoom");
    if (minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, "minZoom 不能大于 maxZoom");
    }
    String format =
        jobParams.get("format") instanceof String f && !f.isBlank()
            ? f.trim().toLowerCase()
            : "png";
    if (!IMAGERY_TILE_FORMATS.contains(format)) {
      throw new BizException(ErrorCode.VALIDATION, "切片格式仅支持 png / webp / jpg");
    }

    String outputName = resolveOutputName(jobParams, source.getName() + "（影像切片）");
    GisDataset derived = createDerivedDataset(source, "imagery", outputName);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.put("minZoom", minZoom);
    jobParams.put("maxZoom", maxZoom);
    jobParams.put("format", format);
    jobParams.putIfAbsent("tileSize", 256);
    jobParams.putIfAbsent("resampling", "bilinear");
    return derived.getId();
  }

  /** 校验三维模型格式转换参数并创建派生 model_3d 数据集记录。 */
  private Long prepareConvertModel3dJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"model_3d".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "三维模型格式转换仅支持 model_3d 数据集");
    }
    if (source.getRawKey() == null || source.getRawKey().isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "源模型数据集缺少原始文件 rawKey");
    }
    String targetFormat =
        jobParams.get("targetFormat") instanceof String tf && !tf.isBlank()
            ? tf.trim().toLowerCase()
            : "glb";
    if (!MODEL_TARGET_FORMATS.contains(targetFormat)) {
      throw new BizException(ErrorCode.VALIDATION, "targetFormat 仅支持 glb / gltf / obj / 3dtiles");
    }
    Object rawUpAxis = jobParams.get("upAxis");
    if (rawUpAxis instanceof String axis && !axis.isBlank()) {
      String normalized = axis.trim().toUpperCase();
      if (!"Y".equals(normalized) && !"Z".equals(normalized)) {
        throw new BizException(ErrorCode.VALIDATION, "upAxis 仅支持 Y 或 Z");
      }
      jobParams.put("upAxis", normalized);
    }

    String outputName =
        resolveOutputName(jobParams, source.getName() + "（" + targetFormat.toUpperCase() + "）");
    GisDataset derived = createDerivedDataset(source, "model_3d", outputName);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.put("targetFormat", targetFormat);
    jobParams.putIfAbsent("draco", false);
    jobParams.putIfAbsent("scale", 1.0);
    return derived.getId();
  }

  /** 校验坐标系重投影参数并创建派生数据集记录（默认目标 EPSG:4490 CGCS2000）。 */
  private Long prepareReprojectJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"vector".equals(source.getCategory()) && !"imagery".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "重投影仅支持 vector 或 imagery 数据集");
    }
    if (!"ready".equals(source.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的数据集支持重投影");
    }
    int targetSrid = toIntParam(jobParams.get("targetSrid"), 4490, 2000, 100000, "targetSrid");

    String targetCrsName = CrsCatalog.resolveDisplayName(targetSrid);
    String outputName =
        resolveOutputName(
            jobParams, source.getName() + "（" + CrsCatalog.resolveShortLabel(targetSrid) + "）");
    GisDataset derived = createDerivedDataset(source, source.getCategory(), outputName);
    derived.setSrid(targetSrid);
    datasetMapper.updateById(derived);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.put("targetSrid", targetSrid);
    jobParams.put("targetCrsName", targetCrsName);
    return derived.getId();
  }

  /** 校验矢量抽稀简化参数并创建派生 vector 数据集记录。 */
  private Long prepareSimplifyJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"vector".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "矢量抽稀仅支持 vector 数据集");
    }
    if (!"ready".equals(source.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的矢量数据集支持抽稀");
    }
    double tolerance = toPositiveDoubleParam(jobParams.get("tolerance"), 0.0001, "tolerance");

    String outputName = resolveOutputName(jobParams, source.getName() + "（抽稀）");
    GisDataset derived = createDerivedDataset(source, "vector", outputName);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.put("tolerance", tolerance);
    jobParams.putIfAbsent("preserveTopology", true);
    return derived.getId();
  }

  /** 校验 DEM 等高线提取参数并创建派生 vector 数据集记录。 */
  private Long prepareContourJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"terrain".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "等高线提取仅支持 terrain 地形数据集");
    }
    if (!"ready".equals(source.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的地形数据集支持提取等高线");
    }
    double interval = toPositiveDoubleParam(jobParams.get("interval"), 50.0, "interval");
    String elevationField =
        jobParams.get("elevationField") instanceof String f && !f.isBlank()
            ? f.trim()
            : "elevation";
    if (!FIELD_NAME_PATTERN.matcher(elevationField).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "elevationField 必须为合法属性字段名");
    }

    String outputName = resolveOutputName(jobParams, source.getName() + "（等高线）");
    GisDataset derived = createDerivedDataset(source, "vector", outputName);

    jobParams.put("sourceDatasetId", source.getId());
    jobParams.put("targetDatasetId", derived.getId());
    jobParams.put("interval", interval);
    jobParams.put("elevationField", elevationField);
    return derived.getId();
  }

  /** 校验钻孔三维地质建模任务参数并将关联数据集置为 processing。 */
  private Long prepareBuildGeologyModelJob(GisDataset source, Map<String, Object> jobParams) {
    if (!"geology".equals(source.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "钻孔地质建模仅支持 geology 地质模型数据集");
    }
    if (source.getRawKey() == null || source.getRawKey().isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "地质模型数据集缺少原始钻孔文件 rawKey");
    }
    Object rawSrid = jobParams.get("srid");
    if (rawSrid == null) {
      throw new BizException(ErrorCode.VALIDATION, "build_geology_model 必须显式指定 srid");
    }
    int srid = toIntParam(rawSrid, 0, 2000, 100000, "srid");

    String interpolation =
        jobParams.get("interpolation") instanceof String interp && !interp.isBlank()
            ? interp.trim().toLowerCase()
            : "kriging";
    if (!GEOLOGY_INTERPOLATIONS.contains(interpolation)) {
      throw new BizException(ErrorCode.VALIDATION, "interpolation 仅支持 kriging、rbf 或 idw");
    }
    int gridSize = toIntParam(jobParams.get("gridSize"), 100, 10, 500, "gridSize");
    double bufferRatio =
        toRangeDoubleParam(jobParams.get("bufferRatio"), 0.1, 0.0, 1.0, "bufferRatio");

    Object rawSchemeId = jobParams.get("schemeId");
    if (rawSchemeId != null) {
      long schemeId = toLongParam(rawSchemeId, "schemeId");
      if (geologySchemeMapper.selectById(schemeId) == null) {
        throw new BizException(ErrorCode.VALIDATION, "关联配色方案不存在: " + schemeId);
      }
      jobParams.put("schemeId", schemeId);
    }

    jobParams.put("srid", srid);
    jobParams.put("interpolation", interpolation);
    jobParams.put("gridSize", gridSize);
    jobParams.put("bufferRatio", bufferRatio);

    source.setSrid(srid);
    source.setStatus("processing");
    datasetMapper.updateById(source);
    return source.getId();
  }

  private static double toRangeDoubleParam(
      Object raw, double defaultValue, double min, double max, String field) {
    if (raw == null) {
      return defaultValue;
    }
    double value;
    if (raw instanceof Number number) {
      value = number.doubleValue();
    } else if (raw instanceof String text && !text.isBlank()) {
      try {
        value = Double.parseDouble(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, field + " 必须为数字");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, field + " 必须为数字");
    }
    if (!Double.isFinite(value) || value < min || value > max) {
      throw new BizException(ErrorCode.VALIDATION, field + " 超出允许范围 [" + min + ", " + max + "]");
    }
    return value;
  }

  private static long toLongParam(Object raw, String field) {
    if (raw instanceof Number number) {
      return number.longValue();
    }
    if (raw instanceof String text && !text.isBlank()) {
      try {
        return Long.parseLong(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, field + " 必须为整数");
      }
    }
    throw new BizException(ErrorCode.VALIDATION, field + " 必须为整数");
  }

  private static double toPositiveDoubleParam(Object raw, double defaultValue, String field) {
    if (raw == null) {
      return defaultValue;
    }
    double value;
    if (raw instanceof Number number) {
      value = number.doubleValue();
    } else if (raw instanceof String text && !text.isBlank()) {
      try {
        value = Double.parseDouble(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, field + " 必须为数字");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, field + " 必须为数字");
    }
    if (!Double.isFinite(value) || value <= 0.0) {
      throw new BizException(ErrorCode.VALIDATION, field + " 必须为大于 0 的有限数值");
    }
    return value;
  }

  private GisDataset createDerivedDataset(GisDataset source, String category, String outputName) {
    GisDataset derived = new GisDataset();
    derived.setTenantId(source.getTenantId() == null ? 0L : source.getTenantId());
    derived.setSourceDatasetId(source.getId());
    derived.setName(outputName);
    derived.setCategory(category);
    derived.setRawKey(source.getRawKey());
    derived.setSrid(source.getSrid() == null ? 4326 : source.getSrid());
    derived.setBbox(source.getBbox());
    derived.setStatus("processing");
    datasetMapper.insert(derived);
    return derived;
  }

  private static String resolveOutputName(Map<String, Object> jobParams, String fallback) {
    String outputName =
        jobParams.get("outputName") instanceof String name && !name.isBlank()
            ? name.trim()
            : fallback;
    return outputName.length() > 160 ? outputName.substring(0, 160) : outputName;
  }

  private static int toIntParam(Object raw, int defaultValue, int min, int max, String field) {
    if (raw == null) {
      return defaultValue;
    }
    int value;
    if (raw instanceof Number number) {
      value = number.intValue();
    } else if (raw instanceof String text && !text.isBlank()) {
      try {
        value = Integer.parseInt(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, field + " 必须为整数");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, field + " 必须为整数");
    }
    if (value < min || value > max) {
      throw new BizException(ErrorCode.VALIDATION, field + " 超出允许范围 [" + min + ", " + max + "]");
    }
    return value;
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
    return (params == null || params.isEmpty()) ? "{}" : writeJson(params);
  }

  private String writeJson(Object value) {
    try {
      return objectMapper.writeValueAsString(value);
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, "任务参数序列化失败");
    }
  }

  static String buildDefaultTaskName(String datasetName, String jobType) {
    String typeLabel = JOB_TYPE_LABELS.getOrDefault(jobType, jobType);
    String name =
        (datasetName != null && !datasetName.isBlank())
            ? datasetName.trim() + " · " + typeLabel
            : typeLabel;
    return name.length() > 160 ? name.substring(0, 160) : name;
  }

  private static GisJobView toView(GisJob job) {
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
