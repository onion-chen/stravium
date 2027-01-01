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
import com.gis.console.entity.gis.dto.ToolboxJobCreateRequest;
import com.gis.console.entity.gis.vo.ToolboxJobView;
import com.gis.console.entity.gis.vo.ToolboxToolView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisJobMapper;
import com.gis.console.mapper.gis.GisOutboxMapper;
import com.gis.console.service.gis.CrsCatalog;
import com.gis.console.service.gis.ToolboxCatalog;
import com.gis.console.service.gis.ToolboxService;
import com.gis.console.service.gis.ToolboxWorkspaceService;
import java.nio.file.Path;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** 数据工坊任务编排实现：校验输入与 17 类单职责工具参数，分配规范输出目录，并同事务写入 gis_jobs + gis_outbox。 */
@Service
public class ToolboxServiceImpl implements ToolboxService {

  private static final long DEFAULT_TENANT_ID = 0L;
  private static final String QUEUE_HEAVY = "heavy";
  private static final String MQ_QUEUE_HEAVY = "gis.jobs.heavy";

  private static final Pattern FIELD_NAME_PATTERN =
      Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
  private static final Pattern HEX_COLOR_PATTERN = Pattern.compile("^#[0-9A-Fa-f]{6}$");

  private static final Set<String> TEXTURE_MODES = Set.of("none", "facade");
  private static final Set<String> TEXTURE_FORMATS = Set.of("original", "webp", "ktx2");
  private static final Set<String> UP_AXES = Set.of("Y", "Z");
  private static final Set<String> POINT_COLOR_MODES = Set.of("rgb", "elevation", "intensity");
  private static final Set<String> TRANSFORM_MODES = Set.of("offset", "absolute");
  private static final Set<String> TILE_PACKAGES = Set.of("mbtiles", "directory", "zip");
  private static final Set<String> TILE_SCHEMES = Set.of("xyz", "tms");
  private static final Set<String> TILE_IMAGE_FORMATS = Set.of("keep", "png", "webp", "jpg");
  private static final Set<String> IMAGERY_TILE_FORMATS = Set.of("png", "webp", "jpg");
  private static final Set<String> RESAMPLINGS = Set.of("nearest", "bilinear", "cubic", "average");
  private static final Set<String> TERRAIN_FORMATS = Set.of("quantized_mesh", "terrain_rgb");
  private static final Set<String> SIMPLE_VECTOR_FORMATS = Set.of("gpkg", "geojson", "shp");
  private static final Set<String> VECTOR_TARGET_FORMATS =
      Set.of("shp", "geojson", "gpkg", "kml", "dxf");
  private static final Set<String> RASTER_TARGET_FORMATS = Set.of("geotiff", "cog", "img");
  private static final Set<String> MODEL_CONVERT_FORMATS = Set.of("glb", "gltf", "obj");
  private static final Set<String> RASTER_EXTENSIONS =
      Set.of("tif", "tiff", "img", "jp2", "dem", "hgt");

  private final GisJobMapper jobMapper;
  private final GisOutboxMapper outboxMapper;
  private final GisDatasetMapper datasetMapper;
  private final ToolboxWorkspaceService workspaceService;
  private final ObjectMapper objectMapper;

  public ToolboxServiceImpl(
      GisJobMapper jobMapper,
      GisOutboxMapper outboxMapper,
      GisDatasetMapper datasetMapper,
      ToolboxWorkspaceService workspaceService,
      ObjectMapper objectMapper) {
    this.jobMapper = jobMapper;
    this.outboxMapper = outboxMapper;
    this.datasetMapper = datasetMapper;
    this.workspaceService = workspaceService;
    this.objectMapper = objectMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public List<ToolboxToolView> listTools() {
    return ToolboxCatalog.listAll();
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<ToolboxJobView> listJobs(
      int page, int size, String toolType, String status, String keyword) {
    Path dataDir = workspaceService.currentDataDir();
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisJob> wrapper = new LambdaQueryWrapper<>();
    wrapper.likeRight(GisJob::getJobType, "toolbox_");
    wrapper.eq(toolType != null && !toolType.isBlank(), GisJob::getJobType, toolType);
    wrapper.eq(status != null && !status.isBlank(), GisJob::getStatus, status);
    if (keyword != null && !keyword.isBlank()) {
      String escaped = SqlLikeUtils.escape(keyword.trim());
      wrapper.apply("task_name ILIKE {0} ESCAPE '\\'", "%" + escaped + "%");
    }
    wrapper.orderByDesc(GisJob::getId);
    IPage<GisJob> result = jobMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, job -> toView(job, dataDir));
  }

  @Override
  @Transactional(readOnly = true)
  public ToolboxJobView getJob(Long id) {
    GisJob job = requireToolboxJob(id);
    return toView(job, workspaceService.currentDataDir());
  }

  @Override
  @Transactional
  public ToolboxJobView submitJob(ToolboxJobCreateRequest request) {
    ToolboxToolView tool =
        ToolboxCatalog.findByType(request.toolType())
            .orElseThrow(() -> new BizException(ErrorCode.VALIDATION, "不支持的工具类型"));

    String inputMode = request.inputMode().trim().toLowerCase(Locale.ROOT);
    if (!tool.supportedInputModes().contains(inputMode)) {
      throw new BizException(ErrorCode.VALIDATION, "该工具不支持所选的输入来源");
    }

    Path dataDir = workspaceService.currentDataDir();
    Map<String, Object> jobParams =
        request.params() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(request.params());

    List<String> resolvedInputPaths = new ArrayList<>();
    GisDataset sourceDataset = null;
    if ("workspace".equals(inputMode)) {
      resolvedInputPaths.addAll(validateWorkspaceInputs(dataDir, request, tool));
    } else {
      sourceDataset = validateDatasetInput(request.datasetId(), tool);
    }

    // 校验工具专属参数并确定输出分类目录与注册数据集类别
    String outputCategory =
        validateAndFillParams(
            tool.toolType(), jobParams, dataDir, sourceDataset, resolvedInputPaths);
    String taskName = resolveTaskName(request.taskName(), tool.name());
    boolean registerAsDataset = Boolean.TRUE.equals(request.registerAsDataset());

    Long jobDatasetId = sourceDataset == null ? null : sourceDataset.getId();
    Long targetDatasetId = null;

    GisJob job = new GisJob();
    job.setTenantId(
        sourceDataset == null || sourceDataset.getTenantId() == null
            ? DEFAULT_TENANT_ID
            : sourceDataset.getTenantId());
    job.setDatasetId(jobDatasetId);
    job.setJobType(tool.toolType());
    job.setQueue(QUEUE_HEAVY);
    job.setTaskName(taskName);
    job.setParamsJson("{}");
    job.setResultJson("{}");
    job.setStatus("pending");
    job.setProgress(0);
    job.setRetryCount(0);
    job.setTraceId(TraceId.current());
    jobMapper.insert(job);

    String outputDir =
        workspaceService.allocateOutputDir(
            dataDir, outputCategory, taskName, job.getId(), request.outputSubdir());

    if (registerAsDataset) {
      Integer derivedSrid = null;
      if (ToolboxCatalog.REPROJECT.equals(tool.toolType())
          && jobParams.get("targetSrid") instanceof Integer targetSrid) {
        derivedSrid = targetSrid;
      } else if (ToolboxCatalog.IMAGERY_TILES.equals(tool.toolType())
          && jobParams.get("tileSrid") instanceof Integer tileSrid) {
        derivedSrid = tileSrid;
      }
      GisDataset derived =
          createDerivedDataset(
              job.getTenantId(),
              sourceDataset,
              resolveDatasetCategory(outputCategory),
              taskName,
              outputDir,
              derivedSrid);
      targetDatasetId = derived.getId();
      job.setDatasetId(targetDatasetId);
    }

    jobParams.put("dataDir", dataDir.toString());
    jobParams.put("outputDir", outputDir);
    jobParams.put("inputMode", inputMode);
    jobParams.put("inputPaths", resolvedInputPaths);
    jobParams.put("registerAsDataset", registerAsDataset);
    if (sourceDataset != null) {
      jobParams.put("sourceDatasetId", sourceDataset.getId());
    }
    if (targetDatasetId != null) {
      jobParams.put("targetDatasetId", targetDatasetId);
    }

    job.setOutputDir(outputDir);
    job.setParamsJson(writeJson(jobParams));
    jobMapper.updateById(job);

    enqueueOutbox(job);
    return toView(job, dataDir);
  }

  @Override
  @Transactional
  public ToolboxJobView retryJob(Long id) {
    GisJob job = requireToolboxJob(id);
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
    return toView(job, workspaceService.currentDataDir());
  }

  @Override
  @Transactional
  public ToolboxJobView cancelJob(Long id) {
    GisJob job = requireToolboxJob(id);
    if (!"pending".equals(job.getStatus()) && !"running".equals(job.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅待执行或运行中的任务允许取消");
    }
    job.setStatus("canceled");
    job.setFinishedAt(OffsetDateTime.now());
    jobMapper.updateById(job);
    return toView(job, workspaceService.currentDataDir());
  }

  private GisJob requireToolboxJob(Long id) {
    GisJob job = jobMapper.selectById(id);
    if (job == null || !ToolboxCatalog.isToolboxJobType(job.getJobType())) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据工坊任务不存在");
    }
    return job;
  }

  private List<String> validateWorkspaceInputs(
      Path dataDir, ToolboxJobCreateRequest request, ToolboxToolView tool) {
    List<String> candidates = new ArrayList<>();
    if (request.inputPaths() != null && !request.inputPaths().isEmpty()) {
      for (String p : request.inputPaths()) {
        if (p != null && !p.isBlank()) {
          candidates.add(p.trim());
        }
      }
    } else if (request.inputPath() != null && !request.inputPath().isBlank()) {
      candidates.add(request.inputPath().trim());
    }
    if (candidates.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "请先选择数据目录中的输入文件或文件夹");
    }
    if (!tool.supportsMultiInput() && candidates.size() > 1) {
      throw new BizException(ErrorCode.VALIDATION, "当前工具一次只支持选择一个输入项");
    }
    List<String> normalized = new ArrayList<>();
    for (String item : candidates) {
      Path resolved = workspaceService.resolveAndValidateInput(dataDir, item);
      normalized.add(dataDir.relativize(resolved).toString().replace('\\', '/'));
    }
    return normalized;
  }

  private GisDataset validateDatasetInput(Long datasetId, ToolboxToolView tool) {
    if (datasetId == null) {
      throw new BizException(ErrorCode.VALIDATION, "请选择平台已有数据集");
    }
    GisDataset dataset = datasetMapper.selectById(datasetId);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "关联数据集不存在");
    }
    if (!"ready".equals(dataset.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅已就绪的数据集支持作为工具输入");
    }
    Set<String> allowedCategories = expectedDatasetCategories(tool.toolType());
    if (!allowedCategories.isEmpty() && !allowedCategories.contains(dataset.getCategory())) {
      throw new BizException(ErrorCode.VALIDATION, "所选数据集类型与当前工具不匹配");
    }
    return dataset;
  }

  private static Set<String> expectedDatasetCategories(String toolType) {
    return switch (toolType) {
      case ToolboxCatalog.WHITE_MODEL_3DTILES,
          ToolboxCatalog.VECTOR_TILES,
          ToolboxCatalog.VECTOR_SIMPLIFY ->
          Set.of("vector");
      case ToolboxCatalog.MODEL_TO_3DTILES,
          ToolboxCatalog.MODEL_CONVERT,
          ToolboxCatalog.TILES3D_TRANSFORM,
          ToolboxCatalog.TILES3D_COMPRESS ->
          Set.of("model_3d");
      case ToolboxCatalog.IMAGERY_TILES -> Set.of("imagery");
      case ToolboxCatalog.TERRAIN_TILES, ToolboxCatalog.DEM_CONTOUR -> Set.of("terrain");
      case ToolboxCatalog.REPROJECT -> Set.of("vector", "imagery", "terrain");
      case ToolboxCatalog.FORMAT_CONVERT -> Set.of("vector", "imagery");
      default -> Set.of();
    };
  }

  private String validateAndFillParams(
      String toolType,
      Map<String, Object> params,
      Path dataDir,
      GisDataset sourceDataset,
      List<String> resolvedInputPaths) {
    return switch (toolType) {
      // ---- 1. 栅格与影像处理 ----
      case ToolboxCatalog.IMAGERY_TILES -> {
        int minZ = toIntRange(params.get("minZoom"), 0, 0, 22, "最小级别");
        int maxZ = toIntRange(params.get("maxZoom"), 16, 0, 22, "最大级别");
        if (minZ > maxZ) {
          throw new BizException(ErrorCode.VALIDATION, "最小级别不能大于最大级别");
        }
        params.put("minZoom", minZ);
        params.put("maxZoom", maxZ);
        params.put("tileSrid", toTileSrid(params.get("tileSrid"), 3857));
        params.put("format", toEnum(params.get("format"), "png", IMAGERY_TILE_FORMATS, "输出格式"));
        params.put(
            "outputPackage",
            toEnum(params.get("outputPackage"), "directory", TILE_PACKAGES, "打包方式"));
        params.put(
            "resampling", toEnum(params.get("resampling"), "bilinear", RESAMPLINGS, "重采样算法"));
        params.put("nodataColor", toOptionalHexColor(params.get("nodataColor"), "无效背景颜色"));
        params.put("nodataTolerance", toIntRange(params.get("nodataTolerance"), 5, 0, 50, "去黑边容差"));
        Integer sourceSrid = toOptionalSrid(params.get("sourceSrid"), "原始坐标系");
        if (sourceSrid != null) {
          params.put("sourceSrid", sourceSrid);
        } else {
          params.remove("sourceSrid");
        }
        yield "imagery";
      }
      // ---- 2. 地形数据处理 ----
      case ToolboxCatalog.TERRAIN_TILES -> {
        params.put(
            "format", toEnum(params.get("format"), "quantized_mesh", TERRAIN_FORMATS, "地形格式"));
        int minZ = toIntRange(params.get("minZoom"), 0, 0, 18, "最小级别");
        int maxZ = toIntRange(params.get("maxZoom"), 14, 0, 18, "最大级别");
        if (minZ > maxZ) {
          throw new BizException(ErrorCode.VALIDATION, "最小级别不能大于最大级别");
        }
        params.put("minZoom", minZ);
        params.put("maxZoom", maxZ);
        params.putIfAbsent("vertexNormals", true);
        params.putIfAbsent("waterMask", false);
        params.put(
            "outputPackage",
            toEnum(params.get("outputPackage"), "directory", TILE_PACKAGES, "打包方式"));
        yield "terrain";
      }
      case ToolboxCatalog.TERRAIN_MOSAIC -> {
        params.put(
            "resampling", toEnum(params.get("resampling"), "bilinear", RESAMPLINGS, "重采样算法"));
        params.put("nodata", toFiniteDouble(params.get("nodata"), -9999.0, "无效高程值"));
        yield "terrain";
      }
      case ToolboxCatalog.DEM_CONTOUR -> {
        params.put("interval", toPositiveDouble(params.get("interval"), 50.0, "等高距"));
        Object rawField = params.get("elevationField");
        String elevationField =
            rawField instanceof String s && !s.isBlank() ? s.trim() : "elevation";
        params.put("elevationField", requireFieldName(elevationField, "高程字段名"));
        params.put(
            "outputFormat",
            toEnum(params.get("outputFormat"), "gpkg", SIMPLE_VECTOR_FORMATS, "输出格式"));
        yield "vector";
      }
      // ---- 3. 矢量与通用加工 ----
      case ToolboxCatalog.VECTOR_TILES -> {
        int minZ = toIntRange(params.get("minZoom"), 0, 0, 20, "最小级别");
        int maxZ = toIntRange(params.get("maxZoom"), 14, 0, 20, "最大级别");
        if (minZ > maxZ) {
          throw new BizException(ErrorCode.VALIDATION, "最小级别不能大于最大级别");
        }
        params.put("minZoom", minZ);
        params.put("maxZoom", maxZ);
        params.put(
            "outputPackage", toEnum(params.get("outputPackage"), "mbtiles", TILE_PACKAGES, "打包方式"));
        params.putIfAbsent("simplify", true);
        yield "vector";
      }
      case ToolboxCatalog.VECTOR_SIMPLIFY -> {
        params.put("tolerance", toPositiveDouble(params.get("tolerance"), 0.0001, "抽稀容差"));
        params.putIfAbsent("preserveTopology", true);
        params.put(
            "outputFormat",
            toEnum(params.get("outputFormat"), "gpkg", SIMPLE_VECTOR_FORMATS, "输出格式"));
        yield "vector";
      }
      case ToolboxCatalog.REPROJECT -> {
        int targetSrid = toIntRange(params.get("targetSrid"), 4490, 2000, 100000, "目标坐标系");
        params.put("targetSrid", targetSrid);
        params.put("targetCrsName", CrsCatalog.resolveDisplayName(targetSrid));
        if (params.get("sourceSrid") != null) {
          params.put(
              "sourceSrid", toIntRange(params.get("sourceSrid"), 4326, 2000, 100000, "源坐标系"));
        }
        params.put(
            "resampling", toEnum(params.get("resampling"), "bilinear", RESAMPLINGS, "重采样算法"));
        yield resolveReprojectOutputCategory(sourceDataset, resolvedInputPaths);
      }
      case ToolboxCatalog.FORMAT_CONVERT -> {
        String dataKind =
            toEnum(params.get("dataKind"), "vector", Set.of("vector", "raster"), "数据类型");
        params.put("dataKind", dataKind);
        if ("raster".equals(dataKind)) {
          params.put(
              "targetFormat",
              toEnum(params.get("targetFormat"), "geotiff", RASTER_TARGET_FORMATS, "目标格式"));
        } else {
          params.put(
              "targetFormat",
              toEnum(params.get("targetFormat"), "gpkg", VECTOR_TARGET_FORMATS, "目标格式"));
        }
        params.putIfAbsent("encoding", "UTF-8");
        yield "raster".equals(dataKind) ? "imagery" : "vector";
      }
      // ---- 4. 三维数据与模型切片 ----
      case ToolboxCatalog.WHITE_MODEL_3DTILES -> {
        String heightField = requireFieldName(params.get("heightField"), "高度字段名");
        params.put("heightField", heightField);
        if (params.get("baseHeightField") instanceof String base && !base.isBlank()) {
          params.put("baseHeightField", requireFieldName(base, "底高字段名"));
        }
        params.put("heightScale", toPositiveDouble(params.get("heightScale"), 1.0, "高度缩放系数"));
        params.put("defaultHeight", toPositiveDouble(params.get("defaultHeight"), 10.0, "默认高度"));
        params.putIfAbsent("color", "#E2E8F0");
        params.put("textureMode", toEnum(params.get("textureMode"), "none", TEXTURE_MODES, "纹理模式"));
        params.put("lodLevels", toIntRange(params.get("lodLevels"), 2, 1, 4, "LOD 层级数"));
        params.putIfAbsent("keepAttributes", true);
        params.putIfAbsent("draco", false);
        yield "tiles3d";
      }
      case ToolboxCatalog.MODEL_TO_3DTILES -> {
        validateOptionalLngLat(params);
        params.putIfAbsent("alt", 0.0);
        params.putIfAbsent("heading", 0.0);
        params.putIfAbsent("pitch", 0.0);
        params.putIfAbsent("roll", 0.0);
        params.put("scale", toPositiveDouble(params.get("scale"), 1.0, "缩放比例"));
        params.put("upAxis", toEnum(params.get("upAxis"), "Y", UP_AXES, "向上坐标轴", true));
        params.putIfAbsent("draco", false);
        params.put(
            "textureFormat",
            toEnum(params.get("textureFormat"), "original", TEXTURE_FORMATS, "纹理格式"));
        params.put(
            "simplifyRatio", toRangeDouble(params.get("simplifyRatio"), 1.0, 0.05, 1.0, "简化比例"));
        yield "tiles3d";
      }
      case ToolboxCatalog.MODEL_CONVERT -> {
        params.put(
            "targetFormat",
            toEnum(params.get("targetFormat"), "glb", MODEL_CONVERT_FORMATS, "目标格式"));
        params.put("upAxis", toEnum(params.get("upAxis"), "Y", UP_AXES, "向上坐标轴", true));
        params.putIfAbsent("draco", false);
        params.put("scale", toPositiveDouble(params.get("scale"), 1.0, "缩放比例"));
        yield "tiles3d";
      }
      case ToolboxCatalog.POINTCLOUD_3DTILES -> {
        params.put(
            "maxPointsPerTile",
            toIntRange(params.get("maxPointsPerTile"), 60000, 1000, 500000, "单瓦片最大点数"));
        params.put("colorMode", toEnum(params.get("colorMode"), "rgb", POINT_COLOR_MODES, "着色模式"));
        params.put(
            "geometricErrorScale",
            toPositiveDouble(params.get("geometricErrorScale"), 1.0, "几何误差系数"));
        params.putIfAbsent("draco", false);
        if (params.get("sourceSrid") != null) {
          params.put(
              "sourceSrid", toIntRange(params.get("sourceSrid"), 4326, 2000, 100000, "源坐标系"));
        }
        yield "tiles3d";
      }
      case ToolboxCatalog.OSGB_3DTILES -> {
        validateOptionalLngLat(params);
        if (params.get("sourceSrid") != null) {
          params.put(
              "sourceSrid", toIntRange(params.get("sourceSrid"), 4326, 2000, 100000, "源坐标系"));
        }
        params.putIfAbsent("draco", false);
        params.put(
            "textureFormat", toEnum(params.get("textureFormat"), "webp", TEXTURE_FORMATS, "纹理格式"));
        params.putIfAbsent("rebuildTopLod", true);
        params.put("maxConcurrency", toIntRange(params.get("maxConcurrency"), 4, 1, 16, "并发线程数"));
        yield "tiles3d";
      }
      // ---- 5. 瓦片与模型后处理 ----
      case ToolboxCatalog.TILES3D_TRANSFORM -> {
        params.put("mode", toEnum(params.get("mode"), "offset", TRANSFORM_MODES, "纠偏模式"));
        validateOptionalLngLat(params);
        params.putIfAbsent("offsetX", 0.0);
        params.putIfAbsent("offsetY", 0.0);
        params.putIfAbsent("offsetZ", 0.0);
        params.putIfAbsent("heading", 0.0);
        params.putIfAbsent("pitch", 0.0);
        params.putIfAbsent("roll", 0.0);
        params.put("scale", toPositiveDouble(params.get("scale"), 1.0, "缩放比例"));
        yield "postprocess";
      }
      case ToolboxCatalog.TILES3D_MERGE -> {
        params.put("geometricError", toPositiveDouble(params.get("geometricError"), 16.0, "几何误差"));
        yield "postprocess";
      }
      case ToolboxCatalog.TILES3D_COMPRESS -> {
        params.putIfAbsent("draco", true);
        params.put(
            "textureFormat", toEnum(params.get("textureFormat"), "webp", TEXTURE_FORMATS, "纹理格式"));
        params.putIfAbsent("upgradeTo11", false);
        yield "postprocess";
      }
      case ToolboxCatalog.TILES_PACKAGE -> {
        params.put(
            "outputFormat", toEnum(params.get("outputFormat"), "mbtiles", TILE_PACKAGES, "输出格式"));
        params.put("tileScheme", toEnum(params.get("tileScheme"), "xyz", TILE_SCHEMES, "瓦片编号规则"));
        params.put(
            "imageFormat", toEnum(params.get("imageFormat"), "keep", TILE_IMAGE_FORMATS, "图片格式"));
        if (params.get("minZoom") != null || params.get("maxZoom") != null) {
          int minZ = toIntRange(params.get("minZoom"), 0, 0, 22, "最小级别");
          int maxZ = toIntRange(params.get("maxZoom"), 18, 0, 22, "最大级别");
          if (minZ > maxZ) {
            throw new BizException(ErrorCode.VALIDATION, "最小级别不能大于最大级别");
          }
          params.put("minZoom", minZ);
          params.put("maxZoom", maxZ);
        }
        yield "postprocess";
      }
      default -> throw new BizException(ErrorCode.VALIDATION, "不支持的工具类型");
    };
  }

  private static String resolveReprojectOutputCategory(
      GisDataset sourceDataset, List<String> resolvedInputPaths) {
    if (sourceDataset != null) {
      String category = sourceDataset.getCategory();
      if ("imagery".equals(category) || "terrain".equals(category)) {
        return category;
      }
      return "vector";
    }
    if (!resolvedInputPaths.isEmpty()) {
      String first = resolvedInputPaths.get(0).toLowerCase(Locale.ROOT);
      int dot = first.lastIndexOf('.');
      if (dot >= 0 && dot < first.length() - 1) {
        String ext = first.substring(dot + 1);
        if (RASTER_EXTENSIONS.contains(ext)) {
          return "imagery";
        }
      }
    }
    return "vector";
  }

  private static String resolveDatasetCategory(String outputCategory) {
    return switch (outputCategory) {
      case "tiles3d", "postprocess" -> "model_3d";
      case "imagery" -> "imagery";
      case "terrain" -> "terrain";
      default -> "vector";
    };
  }

  private GisDataset createDerivedDataset(
      Long tenantId,
      GisDataset sourceDataset,
      String category,
      String taskName,
      String outputDir,
      Integer overrideSrid) {
    GisDataset derived = new GisDataset();
    derived.setTenantId(tenantId == null ? DEFAULT_TENANT_ID : tenantId);
    derived.setSourceDatasetId(sourceDataset == null ? null : sourceDataset.getId());
    derived.setName(taskName.length() > 160 ? taskName.substring(0, 160) : taskName);
    derived.setCategory(category);
    derived.setRawKey("toolbox/" + outputDir);
    int srid =
        overrideSrid != null
            ? overrideSrid
            : (sourceDataset == null || sourceDataset.getSrid() == null
                ? 4326
                : sourceDataset.getSrid());
    derived.setSrid(srid);
    derived.setBbox(sourceDataset == null ? null : sourceDataset.getBbox());
    derived.setStatus("processing");
    datasetMapper.insert(derived);
    return derived;
  }

  private void enqueueOutbox(GisJob job) {
    Map<String, Object> payload = new LinkedHashMap<>();
    payload.put("jobId", job.getId());
    payload.put("datasetId", job.getDatasetId());
    payload.put("jobType", job.getJobType());
    payload.put("traceId", job.getTraceId());

    GisOutbox outbox = new GisOutbox();
    outbox.setQueueName(MQ_QUEUE_HEAVY);
    outbox.setPayloadJson(writeJson(payload));
    outbox.setTraceId(job.getTraceId());
    outbox.setStatus("pending");
    outbox.setRetryCount(0);
    outboxMapper.insert(outbox);
  }

  private static String resolveTaskName(String rawName, String defaultToolName) {
    if (rawName == null || rawName.isBlank()) {
      return defaultToolName;
    }
    String trimmed = rawName.trim();
    return trimmed.length() > 160 ? trimmed.substring(0, 160) : trimmed;
  }

  private static String requireFieldName(Object raw, String field) {
    if (!(raw instanceof String text) || !FIELD_NAME_PATTERN.matcher(text.trim()).matches()) {
      throw new BizException(ErrorCode.VALIDATION, field + " 必须为合法属性字段名");
    }
    return text.trim();
  }

  private static void validateOptionalLngLat(Map<String, Object> params) {
    if (params.get("lng") != null) {
      params.put("lng", toRangeDouble(params.get("lng"), 0.0, -180.0, 180.0, "经度"));
    }
    if (params.get("lat") != null) {
      params.put("lat", toRangeDouble(params.get("lat"), 0.0, -90.0, 90.0, "纬度"));
    }
  }

  private static String toEnum(Object raw, String fallback, Set<String> allowed, String label) {
    return toEnum(raw, fallback, allowed, label, false);
  }

  private static String toEnum(
      Object raw, String fallback, Set<String> allowed, String label, boolean uppercase) {
    if (raw == null || (raw instanceof String s && s.isBlank())) {
      return fallback;
    }
    if (!(raw instanceof String text)) {
      throw new BizException(ErrorCode.VALIDATION, label + " 参数格式不正确");
    }
    String normalized =
        uppercase ? text.trim().toUpperCase(Locale.ROOT) : text.trim().toLowerCase(Locale.ROOT);
    if (!allowed.contains(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, label + " 不支持当前取值: " + normalized);
    }
    return normalized;
  }

  private static int toIntRange(Object raw, int fallback, int min, int max, String label) {
    if (raw == null) {
      return fallback;
    }
    int value;
    if (raw instanceof Number number) {
      value = number.intValue();
    } else if (raw instanceof String text && !text.isBlank()) {
      try {
        value = Integer.parseInt(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, label + " 必须为整数");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, label + " 必须为整数");
    }
    if (value < min || value > max) {
      throw new BizException(ErrorCode.VALIDATION, label + " 超出允许范围 [" + min + ", " + max + "]");
    }
    return value;
  }

  private static int toTileSrid(Object raw, int fallback) {
    if (raw == null || (raw instanceof String s && s.isBlank())) {
      return fallback;
    }
    int value;
    if (raw instanceof Number number) {
      value = number.intValue();
    } else if (raw instanceof String text) {
      String normalized = text.trim().toUpperCase(Locale.ROOT);
      if (normalized.startsWith("EPSG:")) {
        normalized = normalized.substring(5).trim();
      }
      try {
        value = Integer.parseInt(normalized);
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, "切片坐标系仅支持 3857 或 4326");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, "切片坐标系仅支持 3857 或 4326");
    }
    if (value != 3857 && value != 4326) {
      throw new BizException(ErrorCode.VALIDATION, "切片坐标系仅支持 3857 或 4326");
    }
    return value;
  }

  private static Integer toOptionalSrid(Object raw, String label) {
    if (raw == null || (raw instanceof String s && s.isBlank())) {
      return null;
    }
    int value;
    if (raw instanceof Number number) {
      double asDouble = number.doubleValue();
      if (!Double.isFinite(asDouble) || asDouble != Math.rint(asDouble)) {
        throw new BizException(ErrorCode.VALIDATION, label + " 编号需为 2000–100000 之间的有效数字");
      }
      value = number.intValue();
    } else if (raw instanceof String text) {
      String normalized = text.trim().toUpperCase(Locale.ROOT);
      if (normalized.startsWith("EPSG:")) {
        normalized = normalized.substring(5).trim();
      }
      try {
        value = Integer.parseInt(normalized);
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, label + " 编号需为 2000–100000 之间的有效数字");
      }
    } else {
      throw new BizException(ErrorCode.VALIDATION, label + " 编号需为 2000–100000 之间的有效数字");
    }
    if (value < 2000 || value > 100000) {
      throw new BizException(ErrorCode.VALIDATION, label + " 编号需为 2000–100000 之间的有效数字");
    }
    return value;
  }

  private static String toOptionalHexColor(Object raw, String label) {
    if (raw == null || (raw instanceof String s && s.isBlank())) {
      return "";
    }
    if (!(raw instanceof String text)) {
      throw new BizException(ErrorCode.VALIDATION, label + " 必须为 6 位十六进制颜色值，例如 #000000");
    }
    String trimmed = text.trim();
    if (!HEX_COLOR_PATTERN.matcher(trimmed).matches()) {
      throw new BizException(ErrorCode.VALIDATION, label + " 必须为 6 位十六进制颜色值，例如 #000000");
    }
    return trimmed.toUpperCase(Locale.ROOT);
  }

  private static double toFiniteDouble(Object raw, String label) {
    double value = parseDouble(raw, label);
    if (!Double.isFinite(value)) {
      throw new BizException(ErrorCode.VALIDATION, label + " 必须为有效数字");
    }
    return value;
  }

  private static double toFiniteDouble(Object raw, double fallback, String label) {
    if (raw == null || (raw instanceof String s && s.isBlank())) {
      return fallback;
    }
    return toFiniteDouble(raw, label);
  }

  private static double toPositiveDouble(Object raw, double fallback, String label) {
    if (raw == null) {
      return fallback;
    }
    double value = parseDouble(raw, label);
    if (!Double.isFinite(value) || value <= 0.0) {
      throw new BizException(ErrorCode.VALIDATION, label + " 必须为大于 0 的数字");
    }
    return value;
  }

  private static double toRangeDouble(
      Object raw, double fallback, double min, double max, String label) {
    if (raw == null) {
      return fallback;
    }
    double value = parseDouble(raw, label);
    if (!Double.isFinite(value) || value < min || value > max) {
      throw new BizException(ErrorCode.VALIDATION, label + " 超出允许范围 [" + min + ", " + max + "]");
    }
    return value;
  }

  private static double parseDouble(Object raw, String label) {
    if (raw instanceof Number number) {
      return number.doubleValue();
    }
    if (raw instanceof String text && !text.isBlank()) {
      try {
        return Double.parseDouble(text.trim());
      } catch (NumberFormatException ex) {
        throw new BizException(ErrorCode.VALIDATION, label + " 必须为数字");
      }
    }
    throw new BizException(ErrorCode.VALIDATION, label + " 必须为数字");
  }

  private String writeJson(Object value) {
    try {
      return objectMapper.writeValueAsString(value);
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, "任务参数序列化失败");
    }
  }

  private ToolboxJobView toView(GisJob job, Path dataDir) {
    return new ToolboxJobView(
        job.getId(),
        job.getTaskName(),
        job.getJobType(),
        ToolboxCatalog.resolveToolName(job.getJobType()),
        job.getDatasetId(),
        job.getQueue(),
        job.getStatus(),
        job.getProgress(),
        job.getOutputDir(),
        workspaceService.toFullPath(dataDir, job.getOutputDir()),
        job.getParamsJson(),
        job.getResultJson(),
        job.getErrorMessage(),
        job.getTraceId(),
        job.getStartedAt(),
        job.getFinishedAt(),
        job.getCreatedAt(),
        job.getUpdatedAt());
  }
}
