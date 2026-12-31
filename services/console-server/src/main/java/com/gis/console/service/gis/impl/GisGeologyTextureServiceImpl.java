package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.SqlLikeUtils;
import com.gis.console.common.page.PageQuery;
import com.gis.console.common.page.PageUtils;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.GisGeologyTexture;
import com.gis.console.entity.gis.dto.GisGeologyTextureUpdateRequest;
import com.gis.console.entity.gis.vo.GisGeologyTextureView;
import com.gis.console.mapper.gis.GisGeologyTextureMapper;
import com.gis.console.service.gis.GisGeologyTextureService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.IOException;
import java.io.InputStream;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

/** 地质岩性贴图素材库实现：上传至 gis-styles 桶并严格校验相对 Key 与 MIME 白名单。 */
@Service
public class GisGeologyTextureServiceImpl implements GisGeologyTextureService {

  private static final long DEFAULT_TENANT_ID = 0L;
  private static final Pattern CODE_PATTERN = Pattern.compile("^[a-z0-9][a-z0-9_-]{1,63}$");
  private static final Set<String> ALLOWED_TYPES = Set.of("color_texture", "pattern_mask");
  private static final Map<String, String> EXT_TO_MIME =
      Map.of(
          "png", "image/png",
          "webp", "image/webp",
          "jpg", "image/jpeg",
          "jpeg", "image/jpeg",
          "svg", "image/svg+xml");

  private final GisGeologyTextureMapper textureMapper;
  private final ObjectStorageClient storageClient;
  private final String stylesBucket;
  private final String mapBaseUrl;

  public GisGeologyTextureServiceImpl(
      GisGeologyTextureMapper textureMapper,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties,
      @Value("${app.map.public-base-url:}") String mapBaseUrl) {
    this.textureMapper = textureMapper;
    this.storageClient = storageClient;
    this.stylesBucket = storageProperties.getS3().getStylesBucket();
    this.mapBaseUrl = normalizeBaseUrl(mapBaseUrl);
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisGeologyTextureView> list(
      int page, int size, String lithologyCode, String textureType, String q) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisGeologyTexture> wrapper = new LambdaQueryWrapper<>();
    wrapper.and(w ->
        w.eq(GisGeologyTexture::getIsBuiltin, true)
            .or()
            .eq(GisGeologyTexture::getTenantId, DEFAULT_TENANT_ID));
    wrapper.eq(
        lithologyCode != null && !lithologyCode.isBlank(),
        GisGeologyTexture::getLithologyCode,
        lithologyCode == null ? null : lithologyCode.trim());
    wrapper.eq(
        textureType != null && !textureType.isBlank(),
        GisGeologyTexture::getTextureType,
        textureType == null ? null : textureType.trim());
    if (q != null && !q.isBlank()) {
      String pattern = "%" + SqlLikeUtils.escape(q.trim()) + "%";
      wrapper.apply("(name ILIKE {0} ESCAPE '\\' OR code ILIKE {0} ESCAPE '\\')", pattern);
    }
    wrapper.orderByDesc(GisGeologyTexture::getIsBuiltin).orderByAsc(GisGeologyTexture::getId);
    IPage<GisGeologyTexture> result = textureMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, this::toView);
  }

  @Override
  @Transactional
  public GisGeologyTextureView create(
      String code,
      String name,
      String lithologyCode,
      String textureType,
      Double defaultUvScale,
      String svgPattern,
      MultipartFile file) {
    String safeCode = validateCode(code);
    String safeName = requireText(name, 128, "贴图名称不能为空");
    String safeLithology = requireText(lithologyCode, 64, "岩性编码不能为空");
    String safeType = validateTextureType(textureType == null ? "pattern_mask" : textureType);
    double safeUvScale = validateUvScale(defaultUvScale == null ? 1.0 : defaultUvScale);

    Long existing =
        textureMapper.selectCount(
            new LambdaQueryWrapper<GisGeologyTexture>()
                .eq(GisGeologyTexture::getTenantId, DEFAULT_TENANT_ID)
                .eq(GisGeologyTexture::getCode, safeCode));
    if (existing != null && existing > 0) {
      throw new BizException(ErrorCode.CONFLICT, "贴图编码已存在: " + safeCode);
    }

    String ext = null;
    String contentType = null;
    if (file != null && !file.isEmpty()) {
      ext = extractAndValidateImageExtension(file);
      contentType = EXT_TO_MIME.get(ext);
    } else if (svgPattern == null || svgPattern.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "请上传贴图文件或提供 svgPattern");
    }

    GisGeologyTexture texture = new GisGeologyTexture();
    texture.setTenantId(DEFAULT_TENANT_ID);
    texture.setCode(safeCode);
    texture.setName(safeName);
    texture.setLithologyCode(safeLithology);
    texture.setIsBuiltin(false);
    texture.setTextureType(safeType);
    texture.setSvgPattern(svgPattern == null || svgPattern.isBlank() ? null : svgPattern.trim());
    texture.setDefaultUvScale(safeUvScale);
    textureMapper.insert(texture);

    if (file != null && !file.isEmpty()) {
      String objectKey =
          ObjectStorageClient.validateRelativeKey(
              "geology-textures/" + DEFAULT_TENANT_ID + "/" + texture.getId() + "." + ext);
      uploadTexture(objectKey, file, contentType);
      texture.setObjectKey(objectKey);
      textureMapper.updateById(texture);
    }
    GisGeologyTexture saved = textureMapper.selectById(texture.getId());
    return toView(saved == null ? texture : saved);
  }

  @Override
  @Transactional
  public GisGeologyTextureView update(
      Long id, GisGeologyTextureUpdateRequest request, MultipartFile optionalFile) {
    GisGeologyTexture texture = textureMapper.selectById(id);
    if (texture == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "贴图不存在");
    }
    if (Boolean.TRUE.equals(texture.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置贴图禁止修改");
    }
    if (request != null) {
      if (request.name() != null && !request.name().isBlank()) {
        texture.setName(requireText(request.name(), 128, "贴图名称不能为空"));
      }
      if (request.lithologyCode() != null && !request.lithologyCode().isBlank()) {
        texture.setLithologyCode(requireText(request.lithologyCode(), 64, "岩性编码不能为空"));
      }
      if (request.textureType() != null && !request.textureType().isBlank()) {
        texture.setTextureType(validateTextureType(request.textureType()));
      }
      if (request.defaultUvScale() != null) {
        texture.setDefaultUvScale(validateUvScale(request.defaultUvScale()));
      }
      if (request.svgPattern() != null) {
        texture.setSvgPattern(request.svgPattern().isBlank() ? null : request.svgPattern().trim());
      }
    }

    String oldKey = texture.getObjectKey();
    if (optionalFile != null && !optionalFile.isEmpty()) {
      String ext = extractAndValidateImageExtension(optionalFile);
      String contentType = EXT_TO_MIME.get(ext);
      String newKey =
          ObjectStorageClient.validateRelativeKey(
              "geology-textures/" + texture.getTenantId() + "/" + texture.getId() + "." + ext);
      uploadTexture(newKey, optionalFile, contentType);
      texture.setObjectKey(newKey);
      if (oldKey != null && !oldKey.isBlank() && !oldKey.equals(newKey)) {
        storageClient.deleteObject(stylesBucket, oldKey);
      }
    }

    textureMapper.updateById(texture);
    return toView(texture);
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisGeologyTexture texture = textureMapper.selectById(id);
    if (texture == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "贴图不存在");
    }
    if (Boolean.TRUE.equals(texture.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置贴图禁止删除");
    }
    textureMapper.deleteById(id);
    if (texture.getObjectKey() != null && !texture.getObjectKey().isBlank()) {
      storageClient.deleteObject(stylesBucket, texture.getObjectKey());
    }
  }

  private void uploadTexture(String objectKey, MultipartFile file, String contentType) {
    try (InputStream in = file.getInputStream()) {
      storageClient.putObject(stylesBucket, objectKey, in, file.getSize(), contentType);
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "贴图文件写入对象存储失败");
    }
  }

  private static String validateCode(String code) {
    if (code == null || !CODE_PATTERN.matcher(code.trim()).matches()) {
      throw new BizException(ErrorCode.VALIDATION, "code 仅支持小写字母、数字、短横线与下划线（长度 2–64）");
    }
    return code.trim();
  }

  private static String requireText(String value, int maxLen, String message) {
    if (value == null || value.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, message);
    }
    String trimmed = value.trim();
    if (trimmed.length() > maxLen) {
      throw new BizException(ErrorCode.VALIDATION, "字段长度不能超过 " + maxLen);
    }
    return trimmed;
  }

  private static String validateTextureType(String type) {
    String normalized = type.trim();
    if (!ALLOWED_TYPES.contains(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, "textureType 仅支持 color_texture 或 pattern_mask");
    }
    return normalized;
  }

  private static double validateUvScale(double uvScale) {
    if (!Double.isFinite(uvScale) || uvScale <= 0.0) {
      throw new BizException(ErrorCode.VALIDATION, "defaultUvScale 必须为大于 0 的有限数值");
    }
    return uvScale;
  }

  private static String extractAndValidateImageExtension(MultipartFile file) {
    String filename = file.getOriginalFilename();
    String ext = "";
    if (filename != null) {
      int dot = filename.lastIndexOf('.');
      if (dot >= 0 && dot < filename.length() - 1) {
        ext = filename.substring(dot + 1).toLowerCase(Locale.ROOT);
      }
    }
    if (!EXT_TO_MIME.containsKey(ext)) {
      throw new BizException(ErrorCode.VALIDATION, "贴图文件仅支持 png、webp、jpg、jpeg 或 svg 格式");
    }
    String mime = file.getContentType();
    if (mime != null && !mime.isBlank()) {
      String lowerMime = mime.toLowerCase(Locale.ROOT);
      if (!lowerMime.startsWith("image/") && !lowerMime.equals("application/octet-stream")) {
        throw new BizException(ErrorCode.VALIDATION, "非法的贴图 MIME 类型: " + mime);
      }
    }
    return ext.equals("jpeg") ? "jpg" : ext;
  }

  private GisGeologyTextureView toView(GisGeologyTexture texture) {
    String key = texture.getObjectKey();
    String previewUrl = (key != null && !key.isBlank()) ? mapBaseUrl + "/styles/" + key : null;
    return new GisGeologyTextureView(
        texture.getId(),
        texture.getTenantId(),
        texture.getCode(),
        texture.getName(),
        texture.getLithologyCode(),
        texture.getIsBuiltin(),
        texture.getTextureType(),
        key,
        previewUrl,
        texture.getSvgPattern(),
        texture.getDefaultUvScale(),
        texture.getCreatedAt());
  }

  private static String normalizeBaseUrl(String baseUrl) {
    if (baseUrl == null || baseUrl.isBlank()) {
      return "";
    }
    String trimmed = baseUrl.trim();
    return trimmed.endsWith("/") ? trimmed.substring(0, trimmed.length() - 1) : trimmed;
  }
}
