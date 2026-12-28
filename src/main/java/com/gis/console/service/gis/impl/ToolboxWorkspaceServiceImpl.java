package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.config.ToolboxProperties;
import com.gis.console.entity.gis.GisToolboxSetting;
import com.gis.console.entity.gis.dto.ToolboxSettingUpdateRequest;
import com.gis.console.entity.gis.vo.ToolboxBrowseView;
import com.gis.console.entity.gis.vo.ToolboxCrsInspectView;
import com.gis.console.entity.gis.vo.ToolboxFileEntryView;
import com.gis.console.entity.gis.vo.ToolboxSettingView;
import com.gis.console.mapper.gis.GisToolboxSettingMapper;
import com.gis.console.service.gis.ToolboxWorkspaceService;
import java.io.IOException;
import java.nio.file.FileStore;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 工具箱数据工作目录管理实现：负责目录合法性校验、标准子目录初始化与受控浏览。 */
@Service
public class ToolboxWorkspaceServiceImpl implements ToolboxWorkspaceService {

  private static final long DEFAULT_TENANT_ID = 0L;
  private static final DateTimeFormatter TS_FORMAT =
      DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss").withZone(ZoneOffset.ofHours(8));
  private static final Pattern SAFE_NAME_PATTERN =
      Pattern.compile("[^A-Za-z0-9\\u4e00-\\u9fa5_-]+");
  private static final Pattern ILLEGAL_SEGMENT_CHARS = Pattern.compile("[<>:\"|?*\\x00-\\x1F]");

  private static final Map<String, String> STANDARD_DIRS = buildStandardDirs();

  private static final List<String> FORBIDDEN_POSIX_PREFIXES =
      List.of("/etc", "/proc", "/sys", "/bin", "/sbin", "/usr", "/root", "/dev", "/boot", "/lib");

  private static final List<String> FORBIDDEN_WINDOWS_PREFIXES =
      List.of(
          "c:\\windows",
          "c:\\program files",
          "c:\\program files (x86)",
          "c:\\programdata",
          "c:\\system volume information");

  private final GisToolboxSettingMapper settingMapper;
  private final ToolboxProperties properties;

  public ToolboxWorkspaceServiceImpl(
      GisToolboxSettingMapper settingMapper, ToolboxProperties properties) {
    this.settingMapper = settingMapper;
    this.properties = properties;
  }

  @Override
  @Transactional(readOnly = true)
  public ToolboxSettingView getSettings() {
    GisToolboxSetting setting = findSetting();
    String configuredDir = setting == null ? properties.getDefaultDataDir() : setting.getDataDir();
    boolean autoCreate = setting == null || !Boolean.FALSE.equals(setting.getAutoCreateSubdirs());
    Path dataDir = normalizePathUnchecked(configuredDir);
    boolean exists = Files.isDirectory(dataDir);
    boolean writable = exists && Files.isWritable(dataDir);
    Long usableSpace = resolveUsableSpace(dataDir);
    return new ToolboxSettingView(
        dataDir.toString(),
        exists,
        writable,
        autoCreate,
        properties.parsedAllowedRoots(),
        STANDARD_DIRS,
        usableSpace,
        setting == null ? null : setting.getUpdatedAt());
  }

  @Override
  @Transactional
  public ToolboxSettingView updateSettings(ToolboxSettingUpdateRequest request) {
    String rawDir = request.dataDir().trim();
    Path validated = validateAndNormalizeDataDir(rawDir);
    boolean autoCreate = !Boolean.FALSE.equals(request.autoCreateSubdirs());
    ensureDirExists(validated, "数据工作目录");
    if (autoCreate) {
      ensureStandardDirectories(validated);
    }

    GisToolboxSetting setting = findSetting();
    OffsetDateTime now = OffsetDateTime.now();
    if (setting == null) {
      setting = new GisToolboxSetting();
      setting.setTenantId(DEFAULT_TENANT_ID);
      setting.setDataDir(validated.toString());
      setting.setAutoCreateSubdirs(autoCreate);
      setting.setCreatedAt(now);
      setting.setUpdatedAt(now);
      settingMapper.insert(setting);
    } else {
      setting.setDataDir(validated.toString());
      setting.setAutoCreateSubdirs(autoCreate);
      setting.setUpdatedAt(now);
      settingMapper.updateById(setting);
    }

    return new ToolboxSettingView(
        validated.toString(),
        Files.isDirectory(validated),
        Files.isWritable(validated),
        autoCreate,
        properties.parsedAllowedRoots(),
        STANDARD_DIRS,
        resolveUsableSpace(validated),
        setting.getUpdatedAt());
  }

  @Override
  @Transactional(readOnly = true)
  public ToolboxBrowseView browse(String relativePath, boolean onlyDirs) {
    Path dataDir = currentDataDir();
    ensureDirExists(dataDir, "数据工作目录");
    String cleanRel = normalizeRelativePath(relativePath, true);
    Path targetDir = resolveInside(dataDir, cleanRel);
    if (!Files.exists(targetDir)) {
      throw new BizException(
          ErrorCode.NOT_FOUND, "目录不存在: " + (cleanRel.isEmpty() ? "/" : cleanRel));
    }
    if (!Files.isDirectory(targetDir)) {
      throw new BizException(ErrorCode.VALIDATION, "指定路径不是文件夹");
    }

    int maxEntries = Math.max(1, properties.getMaxBrowseEntries());
    List<ToolboxFileEntryView> entries = new ArrayList<>();
    boolean truncated = false;
    try (Stream<Path> stream = Files.list(targetDir)) {
      List<Path> sorted =
          stream
              .filter(p -> !onlyDirs || Files.isDirectory(p, LinkOption.NOFOLLOW_LINKS))
              .sorted(
                  Comparator.<Path, Boolean>comparing(
                          p -> !Files.isDirectory(p, LinkOption.NOFOLLOW_LINKS))
                      .thenComparing(p -> p.getFileName().toString().toLowerCase(Locale.ROOT)))
              .toList();
      for (Path entry : sorted) {
        if (entries.size() >= maxEntries) {
          truncated = true;
          break;
        }
        entries.add(toFileEntry(dataDir, entry));
      }
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "读取目录内容失败，请检查目录访问权限");
    }

    String parentPath = computeParentRelativePath(cleanRel);
    return new ToolboxBrowseView(dataDir.toString(), cleanRel, parentPath, truncated, entries);
  }

  @Override
  @Transactional(readOnly = true)
  public ToolboxFileEntryView mkdir(String relativePath) {
    Path dataDir = currentDataDir();
    ensureDirExists(dataDir, "数据工作目录");
    String cleanRel = normalizeRelativePath(relativePath, false);
    Path target = resolveInside(dataDir, cleanRel);
    try {
      Files.createDirectories(target);
      return toFileEntry(dataDir, target);
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "创建文件夹失败，请检查名称是否合法及磁盘权限");
    }
  }

  @Override
  @Transactional(readOnly = true)
  public ToolboxCrsInspectView inspectRasterCrs(List<String> relativePaths) {
    Path dataDir = currentDataDir();
    ensureDirExists(dataDir, "数据工作目录");
    List<Path> resolved = new ArrayList<>();
    if (relativePaths != null) {
      for (String rel : relativePaths) {
        if (rel != null && !rel.isBlank()) {
          resolved.add(resolveAndValidateInput(dataDir, rel));
        }
      }
    }
    return RasterCrsInspector.inspect(dataDir, resolved);
  }

  @Override
  @Transactional(readOnly = true)
  public Path currentDataDir() {
    GisToolboxSetting setting = findSetting();
    String configuredDir = setting == null ? properties.getDefaultDataDir() : setting.getDataDir();
    Path dataDir = validateAndNormalizeDataDir(configuredDir);
    if (setting == null || !Boolean.FALSE.equals(setting.getAutoCreateSubdirs())) {
      ensureStandardDirectories(dataDir);
    }
    return dataDir;
  }

  @Override
  public Path resolveAndValidateInput(Path dataDir, String relativePath) {
    String cleanRel = normalizeRelativePath(relativePath, false);
    Path resolved = resolveInside(dataDir, cleanRel);
    if (!Files.exists(resolved)) {
      throw new BizException(ErrorCode.VALIDATION, "所选输入文件或目录不存在: " + cleanRel);
    }
    return resolved;
  }

  @Override
  public String allocateOutputDir(
      Path dataDir, String outputCategory, String taskName, Long jobId, String customSubdir) {
    String safeCategory =
        switch (outputCategory) {
          case "tiles3d", "postprocess", "imagery", "terrain", "vector" -> outputCategory;
          default -> "postprocess";
        };
    Path categoryDir = resolveInside(dataDir, "outputs/" + safeCategory);
    ensureDirExists(categoryDir, "输出分类目录");

    String relSubdir;
    if (customSubdir != null && !customSubdir.isBlank()) {
      String cleaned = normalizeRelativePath(customSubdir, false);
      relSubdir = "outputs/" + safeCategory + "/" + cleaned;
    } else {
      String timestamp = TS_FORMAT.format(Instant.now());
      String safeName = sanitizeSegment(taskName);
      String folderName = timestamp + "_" + safeName + "_" + (jobId == null ? 0L : jobId);
      relSubdir = "outputs/" + safeCategory + "/" + folderName;
    }

    Path outputPath = resolveInside(dataDir, relSubdir);
    ensureDirExists(outputPath, "任务输出目录");
    return relSubdir;
  }

  @Override
  public String toFullPath(Path dataDir, String relativePath) {
    if (relativePath == null || relativePath.isBlank()) {
      return null;
    }
    return dataDir
        .resolve(relativePath.replace('/', java.io.File.separatorChar))
        .normalize()
        .toString();
  }

  private GisToolboxSetting findSetting() {
    LambdaQueryWrapper<GisToolboxSetting> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(GisToolboxSetting::getTenantId, DEFAULT_TENANT_ID);
    return settingMapper.selectOne(wrapper);
  }

  private Path validateAndNormalizeDataDir(String rawDir) {
    if (rawDir == null || rawDir.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "数据目录不能为空");
    }
    String lower = rawDir.toLowerCase(Locale.ROOT);
    if (rawDir.indexOf('\0') >= 0 || lower.contains("/vsi") || lower.contains("\\vsi")) {
      throw new BizException(ErrorCode.VALIDATION, "数据目录路径包含非法字符");
    }
    if (containsParentTraversal(rawDir)) {
      throw new BizException(ErrorCode.VALIDATION, "数据目录路径不允许包含上级跳转符号 (..)");
    }

    Path normalized = normalizePathUnchecked(rawDir);

    // 不允许直接指向磁盘根目录
    if (normalized.getParent() == null) {
      throw new BizException(ErrorCode.VALIDATION, "不能将磁盘根目录直接设为数据工作目录，请指定具体文件夹");
    }

    List<String> allowedRoots = properties.parsedAllowedRoots();
    if (!allowedRoots.isEmpty()) {
      boolean matched = false;
      for (String rootStr : allowedRoots) {
        Path root = normalizePathUnchecked(rootStr);
        if (normalized.startsWith(root)) {
          matched = true;
          break;
        }
      }
      if (!matched) {
        throw new BizException(ErrorCode.VALIDATION, "所选数据目录不在管理员允许的根目录范围内");
      }
    } else {
      assertNotSystemDirectory(normalized);
    }
    return normalized;
  }

  private static void assertNotSystemDirectory(Path path) {
    String normStr = path.toString();
    String lower = normStr.toLowerCase(Locale.ROOT);
    for (String prefix : FORBIDDEN_POSIX_PREFIXES) {
      if (lower.equals(prefix) || lower.startsWith(prefix + "/")) {
        throw new BizException(ErrorCode.VALIDATION, "不能将系统敏感目录设为数据工作目录");
      }
    }
    for (String prefix : FORBIDDEN_WINDOWS_PREFIXES) {
      if (lower.equals(prefix) || lower.startsWith(prefix + "\\")) {
        throw new BizException(ErrorCode.VALIDATION, "不能将系统敏感目录设为数据工作目录");
      }
    }
  }

  private static Path normalizePathUnchecked(String rawDir) {
    try {
      return Paths.get(rawDir).toAbsolutePath().normalize();
    } catch (InvalidPathException ex) {
      throw new BizException(ErrorCode.VALIDATION, "数据目录路径格式不正确");
    }
  }

  private static String normalizeRelativePath(String rawPath, boolean allowEmpty) {
    if (rawPath == null || rawPath.isBlank()) {
      if (allowEmpty) {
        return "";
      }
      throw new BizException(ErrorCode.VALIDATION, "路径不能为空");
    }
    String normalized = rawPath.trim().replace('\\', '/');
    String lower = normalized.toLowerCase(Locale.ROOT);
    if (normalized.indexOf('\0') >= 0 || lower.contains("/vsi")) {
      throw new BizException(ErrorCode.VALIDATION, "路径包含非法字符");
    }
    if (normalized.startsWith("/") || normalized.matches("^[A-Za-z]:.*")) {
      throw new BizException(ErrorCode.VALIDATION, "请使用相对于数据工作目录的路径，不支持绝对路径");
    }
    while (normalized.startsWith("./")) {
      normalized = normalized.substring(2);
    }
    while (normalized.endsWith("/")) {
      normalized = normalized.substring(0, normalized.length() - 1);
    }
    if (normalized.isEmpty()) {
      if (allowEmpty) {
        return "";
      }
      throw new BizException(ErrorCode.VALIDATION, "路径不能为空");
    }
    String[] segments = normalized.split("/");
    List<String> cleanSegments = new ArrayList<>();
    for (String seg : segments) {
      if (seg.isEmpty() || ".".equals(seg)) {
        continue;
      }
      if ("..".equals(seg)) {
        throw new BizException(ErrorCode.VALIDATION, "路径不允许包含上级跳转符号 (..)");
      }
      if (ILLEGAL_SEGMENT_CHARS.matcher(seg).find()) {
        throw new BizException(ErrorCode.VALIDATION, "目录或文件名包含不支持的特殊字符");
      }
      cleanSegments.add(seg);
    }
    if (cleanSegments.isEmpty()) {
      if (allowEmpty) {
        return "";
      }
      throw new BizException(ErrorCode.VALIDATION, "路径不能为空");
    }
    return String.join("/", cleanSegments);
  }

  private static Path resolveInside(Path root, String relativePath) {
    Path resolved =
        relativePath.isEmpty() ? root : root.resolve(relativePath).toAbsolutePath().normalize();
    if (!resolved.startsWith(root)) {
      throw new BizException(ErrorCode.VALIDATION, "访问路径超出数据工作目录范围");
    }
    return resolved;
  }

  private static boolean containsParentTraversal(String raw) {
    String[] segments = raw.replace('\\', '/').split("/");
    for (String seg : segments) {
      if ("..".equals(seg)) {
        return true;
      }
    }
    return false;
  }

  private void ensureStandardDirectories(Path dataDir) {
    ensureDirExists(dataDir, "数据工作目录");
    for (String rel : STANDARD_DIRS.values()) {
      ensureDirExists(resolveInside(dataDir, rel), "标准子目录");
    }
  }

  private static void ensureDirExists(Path dir, String label) {
    try {
      Files.createDirectories(dir);
    } catch (IOException ex) {
      throw new BizException(ErrorCode.VALIDATION, label + "创建或访问失败，请检查路径与写入权限");
    }
  }

  private static ToolboxFileEntryView toFileEntry(Path dataDir, Path entry) {
    boolean isDir = Files.isDirectory(entry, LinkOption.NOFOLLOW_LINKS);
    long size = 0L;
    OffsetDateTime modified = null;
    try {
      if (!isDir) {
        size = Files.size(entry);
      }
      modified = Files.getLastModifiedTime(entry).toInstant().atOffset(ZoneOffset.UTC);
    } catch (IOException ignored) {
      // 忽略单个文件元数据读取异常
    }
    String name = entry.getFileName().toString();
    String rel = dataDir.relativize(entry).toString().replace('\\', '/');
    String ext = "";
    if (!isDir) {
      int dot = name.lastIndexOf('.');
      if (dot >= 0 && dot < name.length() - 1) {
        ext = name.substring(dot + 1).toLowerCase(Locale.ROOT);
      }
    }
    return new ToolboxFileEntryView(name, rel, isDir, size, modified, ext);
  }

  private static String computeParentRelativePath(String currentRel) {
    if (currentRel == null || currentRel.isEmpty()) {
      return null;
    }
    int slash = currentRel.lastIndexOf('/');
    return slash < 0 ? "" : currentRel.substring(0, slash);
  }

  private static String sanitizeSegment(String name) {
    if (name == null || name.isBlank()) {
      return "task";
    }
    String cleaned = SAFE_NAME_PATTERN.matcher(name.trim()).replaceAll("_");
    cleaned = cleaned.replaceAll("^_+|_+$", "");
    if (cleaned.isEmpty()) {
      return "task";
    }
    return cleaned.length() > 40 ? cleaned.substring(0, 40) : cleaned;
  }

  private static Long resolveUsableSpace(Path path) {
    try {
      Path target = Files.exists(path) ? path : path.getParent();
      if (target == null || !Files.exists(target)) {
        return null;
      }
      FileStore store = Files.getFileStore(target);
      return store.getUsableSpace();
    } catch (IOException ignored) {
      return null;
    }
  }

  private static Map<String, String> buildStandardDirs() {
    Map<String, String> map = new LinkedHashMap<>();
    map.put("inputs", "inputs");
    map.put("tiles3d", "outputs/tiles3d");
    map.put("postprocess", "outputs/postprocess");
    map.put("imagery", "outputs/imagery");
    map.put("terrain", "outputs/terrain");
    map.put("vector", "outputs/vector");
    map.put("tmp", ".tmp");
    return map;
  }
}
