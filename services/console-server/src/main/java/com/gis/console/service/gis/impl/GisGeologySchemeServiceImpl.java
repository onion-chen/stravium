package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisGeologyScheme;
import com.gis.console.entity.gis.GisGeologyTexture;
import com.gis.console.entity.gis.dto.GisGeologySchemeRule;
import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import com.gis.console.mapper.gis.GisGeologySchemeMapper;
import com.gis.console.mapper.gis.GisGeologyTextureMapper;
import com.gis.console.service.gis.GisGeologySchemeService;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.ObjectMapper;

/** 地质配色与贴图方案实现：严格校验规则结构、贴图归属与内置保护，支持复制派生和租户默认方案切换。 */
@Service
public class GisGeologySchemeServiceImpl implements GisGeologySchemeService {

  private static final long DEFAULT_TENANT_ID = 0L;
  private static final Set<String> ALLOWED_FILL_MODES =
      Set.of("solid", "texture", "tinted_texture");
  private static final Pattern HEX_COLOR_PATTERN =
      Pattern.compile("^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$");

  private final GisGeologySchemeMapper schemeMapper;
  private final GisGeologyTextureMapper textureMapper;
  private final ObjectMapper objectMapper;

  public GisGeologySchemeServiceImpl(
      GisGeologySchemeMapper schemeMapper,
      GisGeologyTextureMapper textureMapper,
      ObjectMapper objectMapper) {
    this.schemeMapper = schemeMapper;
    this.textureMapper = textureMapper;
    this.objectMapper = objectMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisGeologySchemeView> list() {
    List<GisGeologyScheme> schemes =
        schemeMapper.selectList(
            new LambdaQueryWrapper<GisGeologyScheme>()
                .and(w ->
                    w.eq(GisGeologyScheme::getIsBuiltin, true)
                        .or()
                        .eq(GisGeologyScheme::getTenantId, DEFAULT_TENANT_ID))
                .orderByDesc(GisGeologyScheme::getIsDefault)
                .orderByDesc(GisGeologyScheme::getIsBuiltin)
                .orderByAsc(GisGeologyScheme::getId));
    if (schemes == null || schemes.isEmpty()) {
      return List.of();
    }
    return schemes.stream().map(this::toView).toList();
  }

  @Override
  @Transactional(readOnly = true)
  public GisGeologySchemeView get(Long id) {
    GisGeologyScheme scheme = requireScheme(id);
    return toView(scheme);
  }

  @Override
  @Transactional
  public GisGeologySchemeView create(GisGeologySchemeSaveRequest request) {
    List<GisGeologySchemeRule> normalizedRules = validateAndNormalizeRules(request.rules());
    boolean makeDefault = Boolean.TRUE.equals(request.isDefault());
    if (makeDefault) {
      clearDefaultFlag(DEFAULT_TENANT_ID);
    }

    GisGeologyScheme scheme = new GisGeologyScheme();
    scheme.setTenantId(DEFAULT_TENANT_ID);
    scheme.setName(request.name().trim());
    scheme.setDescription(trimOrNull(request.description()));
    scheme.setIsBuiltin(false);
    scheme.setIsDefault(makeDefault);
    scheme.setRulesJson(serializeRules(normalizedRules));
    schemeMapper.insert(scheme);

    GisGeologyScheme saved = schemeMapper.selectById(scheme.getId());
    return toView(saved == null ? scheme : saved);
  }

  @Override
  @Transactional
  public GisGeologySchemeView cloneScheme(Long id, String customName) {
    GisGeologyScheme source = requireScheme(id);
    String name =
        (customName != null && !customName.isBlank())
            ? customName.trim()
            : source.getName() + "（副本）";
    if (name.length() > 128) {
      name = name.substring(0, 128);
    }

    GisGeologyScheme copy = new GisGeologyScheme();
    copy.setTenantId(DEFAULT_TENANT_ID);
    copy.setName(name);
    copy.setDescription(source.getDescription());
    copy.setIsBuiltin(false);
    copy.setIsDefault(false);
    copy.setRulesJson(source.getRulesJson() == null ? "[]" : source.getRulesJson());
    schemeMapper.insert(copy);

    GisGeologyScheme saved = schemeMapper.selectById(copy.getId());
    return toView(saved == null ? copy : saved);
  }

  @Override
  @Transactional
  public GisGeologySchemeView update(Long id, GisGeologySchemeSaveRequest request) {
    GisGeologyScheme scheme = requireScheme(id);
    if (Boolean.TRUE.equals(scheme.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置配色方案禁止修改，请复制派生后编辑");
    }
    List<GisGeologySchemeRule> normalizedRules = validateAndNormalizeRules(request.rules());
    if (Boolean.TRUE.equals(request.isDefault()) && !Boolean.TRUE.equals(scheme.getIsDefault())) {
      clearDefaultFlag(scheme.getTenantId() == null ? DEFAULT_TENANT_ID : scheme.getTenantId());
      scheme.setIsDefault(true);
    } else if (Boolean.FALSE.equals(request.isDefault())) {
      scheme.setIsDefault(false);
    }
    scheme.setName(request.name().trim());
    scheme.setDescription(trimOrNull(request.description()));
    scheme.setRulesJson(serializeRules(normalizedRules));
    scheme.setUpdatedAt(OffsetDateTime.now());
    schemeMapper.updateById(scheme);
    return toView(scheme);
  }

  @Override
  @Transactional
  public GisGeologySchemeView setDefault(Long id) {
    GisGeologyScheme scheme = requireScheme(id);
    long tenantId = scheme.getTenantId() == null ? DEFAULT_TENANT_ID : scheme.getTenantId();
    clearDefaultFlag(tenantId);
    scheme.setIsDefault(true);
    scheme.setUpdatedAt(OffsetDateTime.now());
    schemeMapper.updateById(scheme);
    return toView(scheme);
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisGeologyScheme scheme = requireScheme(id);
    if (Boolean.TRUE.equals(scheme.getIsBuiltin())) {
      throw new BizException(ErrorCode.FORBIDDEN, "系统内置配色方案禁止删除");
    }
    schemeMapper.deleteById(id);
  }

  private void clearDefaultFlag(long tenantId) {
    schemeMapper.update(
        null,
        new LambdaUpdateWrapper<GisGeologyScheme>()
            .eq(GisGeologyScheme::getTenantId, tenantId)
            .eq(GisGeologyScheme::getIsDefault, true)
            .set(GisGeologyScheme::getIsDefault, false)
            .set(GisGeologyScheme::getUpdatedAt, OffsetDateTime.now()));
  }

  private GisGeologyScheme requireScheme(Long id) {
    GisGeologyScheme scheme = schemeMapper.selectById(id);
    if (scheme == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "配色方案不存在");
    }
    return scheme;
  }

  private List<GisGeologySchemeRule> validateAndNormalizeRules(List<GisGeologySchemeRule> rules) {
    if (rules == null) {
      throw new BizException(ErrorCode.VALIDATION, "rules 不能为空");
    }
    List<GisGeologySchemeRule> normalized = new ArrayList<>(rules.size());
    for (int i = 0; i < rules.size(); i++) {
      GisGeologySchemeRule rule = rules.get(i);
      if (rule == null) {
        throw new BizException(ErrorCode.VALIDATION, "rules[" + i + "] 不能为空");
      }
      String stratumCode = trimOrNull(rule.stratumCode());
      String lithologyCode = trimOrNull(rule.lithologyCode());
      List<String> keywords = normalizeKeywords(rule.matchKeywords());
      if (stratumCode == null && lithologyCode == null && keywords.isEmpty()) {
        throw new BizException(
            ErrorCode.VALIDATION,
            "rules[" + i + "] 至少需包含 stratumCode、lithologyCode 或 matchKeywords 之一");
      }

      String fillMode = trimOrNull(rule.fillMode());
      if (fillMode == null || !ALLOWED_FILL_MODES.contains(fillMode)) {
        throw new BizException(
            ErrorCode.VALIDATION, "rules[" + i + "].fillMode 仅支持 solid、texture 或 tinted_texture");
      }

      String color = trimOrNull(rule.color());
      if (color == null || !HEX_COLOR_PATTERN.matcher(color).matches()) {
        throw new BizException(
            ErrorCode.VALIDATION, "rules[" + i + "].color 必填且须为合法 Hex 颜色（如 #C8A97E）");
      }

      Long textureId = rule.textureId();
      if (textureId != null) {
        GisGeologyTexture texture = textureMapper.selectById(textureId);
        if (texture == null) {
          throw new BizException(
              ErrorCode.VALIDATION, "rules[" + i + "].textureId 关联的贴图不存在: " + textureId);
        }
        boolean accessible =
            Boolean.TRUE.equals(texture.getIsBuiltin())
                || Long.valueOf(DEFAULT_TENANT_ID).equals(texture.getTenantId());
        if (!accessible) {
          throw new BizException(
              ErrorCode.FORBIDDEN, "rules[" + i + "].textureId 无权引用该租户贴图: " + textureId);
        }
      }

      double uvScale = rule.uvScale() == null ? 1.0 : rule.uvScale();
      if (!Double.isFinite(uvScale) || uvScale <= 0.0) {
        throw new BizException(ErrorCode.VALIDATION, "rules[" + i + "].uvScale 必须为大于 0 的数值");
      }
      double opacity = rule.opacity() == null ? 1.0 : rule.opacity();
      if (!Double.isFinite(opacity) || opacity < 0.0 || opacity > 1.0) {
        throw new BizException(ErrorCode.VALIDATION, "rules[" + i + "].opacity 必须在 [0, 1] 范围内");
      }
      double roughness = rule.roughness() == null ? 0.85 : rule.roughness();
      if (!Double.isFinite(roughness) || roughness < 0.0 || roughness > 1.0) {
        throw new BizException(ErrorCode.VALIDATION, "rules[" + i + "].roughness 必须在 [0, 1] 范围内");
      }

      normalized.add(
          new GisGeologySchemeRule(
              stratumCode,
              lithologyCode,
              keywords,
              fillMode,
              color.toUpperCase(),
              textureId,
              uvScale,
              opacity,
              roughness));
    }
    return normalized;
  }

  private static List<String> normalizeKeywords(List<String> keywords) {
    if (keywords == null || keywords.isEmpty()) {
      return List.of();
    }
    List<String> cleaned = new ArrayList<>();
    for (String kw : keywords) {
      if (kw != null && !kw.isBlank()) {
        cleaned.add(kw.trim());
      }
    }
    return cleaned;
  }

  private String serializeRules(List<GisGeologySchemeRule> rules) {
    try {
      return objectMapper.writeValueAsString(rules);
    } catch (RuntimeException ex) {
      throw new BizException(ErrorCode.VALIDATION, "配色方案规则序列化失败");
    }
  }

  private List<GisGeologySchemeRule> parseRules(String json) {
    if (json == null || json.isBlank()) {
      return List.of();
    }
    try {
      return objectMapper.readValue(json, new TypeReference<List<GisGeologySchemeRule>>() {});
    } catch (RuntimeException ex) {
      return List.of();
    }
  }

  private GisGeologySchemeView toView(GisGeologyScheme scheme) {
    return new GisGeologySchemeView(
        scheme.getId(),
        scheme.getTenantId(),
        scheme.getName(),
        scheme.getDescription(),
        scheme.getIsBuiltin(),
        scheme.getIsDefault(),
        parseRules(scheme.getRulesJson()),
        scheme.getCreatedAt(),
        scheme.getUpdatedAt());
  }

  private static String trimOrNull(String value) {
    if (value == null || value.isBlank()) {
      return null;
    }
    return value.trim();
  }
}
