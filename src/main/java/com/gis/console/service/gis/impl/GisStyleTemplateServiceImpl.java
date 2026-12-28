package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisStyleTemplate;
import com.gis.console.entity.gis.dto.GisStyleTemplateSaveRequest;
import com.gis.console.entity.gis.vo.GisStyleTemplateView;
import com.gis.console.mapper.gis.GisStyleTemplateMapper;
import com.gis.console.service.gis.GisStyleTemplateService;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** 图层样式模板库服务实现：内置模板只读，自定义模板保存前严格校验样式合法性。 */
@Service
public class GisStyleTemplateServiceImpl implements GisStyleTemplateService {

  private static final Set<String> ALLOWED_CATEGORIES = Set.of("vector", "imagery");
  private static final Set<String> ALLOWED_GEOMETRY_TYPES =
      Set.of("point", "line", "polygon", "raster", "mixed");

  private final GisStyleTemplateMapper templateMapper;
  private final MapnikStyleBuilder styleBuilder;
  private final ObjectMapper objectMapper;

  public GisStyleTemplateServiceImpl(
      GisStyleTemplateMapper templateMapper,
      MapnikStyleBuilder styleBuilder,
      ObjectMapper objectMapper) {
    this.templateMapper = templateMapper;
    this.styleBuilder = styleBuilder;
    this.objectMapper = objectMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisStyleTemplateView> list(String category, String geometryType) {
    LambdaQueryWrapper<GisStyleTemplate> wrapper = new LambdaQueryWrapper<>();
    if (category != null && !category.isBlank()) {
      String normalized = category.trim().toLowerCase(Locale.ROOT);
      wrapper.eq(GisStyleTemplate::getCategory, normalized);
    }
    if (geometryType != null && !geometryType.isBlank()) {
      String normalized = geometryType.trim().toLowerCase(Locale.ROOT);
      wrapper.eq(GisStyleTemplate::getGeometryType, normalized);
    }
    wrapper
        .orderByDesc(GisStyleTemplate::getIsBuiltin)
        .orderByDesc(GisStyleTemplate::getUpdatedAt)
        .orderByDesc(GisStyleTemplate::getId);
    return templateMapper.selectList(wrapper).stream().map(this::toView).toList();
  }

  @Override
  @Transactional
  public GisStyleTemplateView create(GisStyleTemplateSaveRequest request) {
    String category = validateCategory(request.category());
    String geometryType = validateGeometryType(request.geometryType());
    validateStyle(category, request);

    GisStyleTemplate template = new GisStyleTemplate();
    template.setTenantId(0L);
    template.setName(request.name().trim());
    template.setDescription(trimOrNull(request.description()));
    template.setCategory(category);
    template.setGeometryType(geometryType);
    template.setStyleJson(serializeStyle(request));
    template.setIsBuiltin(false);
    OffsetDateTime now = OffsetDateTime.now();
    template.setCreatedAt(now);
    template.setUpdatedAt(now);
    templateMapper.insert(template);
    return toView(template);
  }

  @Override
  @Transactional
  public GisStyleTemplateView update(Long id, GisStyleTemplateSaveRequest request) {
    GisStyleTemplate existing = templateMapper.selectById(id);
    if (existing == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "样式模板不存在");
    }
    if (Boolean.TRUE.equals(existing.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置模板不支持修改，请另存为新模板");
    }
    String category = validateCategory(request.category());
    String geometryType = validateGeometryType(request.geometryType());
    validateStyle(category, request);

    existing.setName(request.name().trim());
    existing.setDescription(trimOrNull(request.description()));
    existing.setCategory(category);
    existing.setGeometryType(geometryType);
    existing.setStyleJson(serializeStyle(request));
    existing.setUpdatedAt(OffsetDateTime.now());
    templateMapper.updateById(existing);
    return toView(existing);
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisStyleTemplate existing = templateMapper.selectById(id);
    if (existing == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "样式模板不存在");
    }
    if (Boolean.TRUE.equals(existing.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置模板不支持删除");
    }
    templateMapper.deleteById(id);
  }

  private void validateStyle(String category, GisStyleTemplateSaveRequest request) {
    if ("imagery".equals(category)) {
      styleBuilder.validateImageryStyle(request.style());
    } else {
      styleBuilder.validateVectorStyle(request.style());
    }
  }

  private String serializeStyle(GisStyleTemplateSaveRequest request) {
    try {
      return objectMapper.writeValueAsString(request.style());
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, "样式配置序列化失败");
    }
  }

  private static String validateCategory(String raw) {
    String normalized = raw == null ? "" : raw.trim().toLowerCase(Locale.ROOT);
    if (!ALLOWED_CATEGORIES.contains(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, "适用类别仅支持 vector 或 imagery");
    }
    return normalized;
  }

  private static String validateGeometryType(String raw) {
    String normalized = raw == null ? "" : raw.trim().toLowerCase(Locale.ROOT);
    if (!ALLOWED_GEOMETRY_TYPES.contains(normalized)) {
      throw new BizException(ErrorCode.VALIDATION, "适用几何类型仅支持 point、line、polygon、raster 或 mixed");
    }
    return normalized;
  }

  private static String trimOrNull(String raw) {
    if (raw == null || raw.isBlank()) {
      return null;
    }
    return raw.trim();
  }

  private GisStyleTemplateView toView(GisStyleTemplate template) {
    return new GisStyleTemplateView(
        template.getId(),
        template.getTenantId(),
        template.getName(),
        template.getDescription(),
        template.getCategory(),
        template.getGeometryType(),
        template.getStyleJson(),
        template.getIsBuiltin(),
        template.getCreatedAt(),
        template.getUpdatedAt());
  }
}
