package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.entity.admin.GisApiKey;
import com.onion.codelab.entity.admin.dto.GisApiKeyCreateRequest;
import com.onion.codelab.entity.admin.vo.GisApiKeyCreatedView;
import com.onion.codelab.entity.admin.vo.GisApiKeyView;
import com.onion.codelab.mapper.admin.GisApiKeyMapper;
import com.onion.codelab.service.admin.GisApiKeyAdminService;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.OffsetDateTime;
import java.util.HexFormat;
import java.util.List;
import java.util.Optional;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * API Key 管理实现：使用 {@link SecureRandom} 签发随机密钥，数据库仅存 SHA-256 十六进制哈希。
 *
 * <p>明文格式为 {@code ocl_<8位前缀>_<32位随机hex>}，仅在创建响应中返回一次。
 */
@Service
public class GisApiKeyAdminServiceImpl implements GisApiKeyAdminService {

  private static final SecureRandom RANDOM = new SecureRandom();
  private final GisApiKeyMapper apiKeyMapper;

  public GisApiKeyAdminServiceImpl(GisApiKeyMapper apiKeyMapper) {
    this.apiKeyMapper = apiKeyMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisApiKeyView> list() {
    LambdaQueryWrapper<GisApiKey> wrapper =
        new LambdaQueryWrapper<GisApiKey>().orderByDesc(GisApiKey::getId);
    return apiKeyMapper.selectList(wrapper).stream()
        .map(item ->
            new GisApiKeyView(
                item.getId(),
                item.getName(),
                item.getKeyPrefix(),
                item.getScopes(),
                item.getExpiresAt(),
                item.getRevoked(),
                item.getCreatedAt()))
        .toList();
  }

  @Override
  @Transactional
  public GisApiKeyCreatedView create(GisApiKeyCreateRequest request) {
    String prefix = "ocl_" + randomHex(4);
    String plainKey = prefix + "_" + randomHex(16);
    String scopes =
        (request.scopes() == null || request.scopes().isBlank())
            ? "ogc:read"
            : request.scopes().trim();

    GisApiKey entity = new GisApiKey();
    entity.setTenantId(0L);
    entity.setName(request.name().trim());
    entity.setKeyPrefix(prefix);
    entity.setKeyHash(sha256Hex(plainKey));
    entity.setScopes(scopes);
    entity.setExpiresAt(request.expiresAt());
    entity.setRevoked(false);
    apiKeyMapper.insert(entity);

    return new GisApiKeyCreatedView(
        entity.getId(),
        entity.getName(),
        entity.getKeyPrefix(),
        plainKey,
        entity.getScopes(),
        entity.getExpiresAt(),
        entity.getCreatedAt());
  }

  @Override
  @Transactional
  public void revoke(Long id) {
    GisApiKey entity = apiKeyMapper.selectById(id);
    if (entity == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "API Key 不存在");
    }
    entity.setRevoked(true);
    apiKeyMapper.updateById(entity);
  }

  @Override
  @Transactional(readOnly = true)
  public Optional<Long> verifyAndGetTenantId(String rawKey) {
    if (rawKey == null || rawKey.isBlank()) {
      return Optional.empty();
    }
    String hash = sha256Hex(rawKey.trim());
    GisApiKey entity =
        apiKeyMapper.selectOne(
            new LambdaQueryWrapper<GisApiKey>().eq(GisApiKey::getKeyHash, hash).last("LIMIT 1"));
    if (entity == null || Boolean.TRUE.equals(entity.getRevoked())) {
      return Optional.empty();
    }
    if (entity.getExpiresAt() != null && entity.getExpiresAt().isBefore(OffsetDateTime.now())) {
      return Optional.empty();
    }
    return Optional.of(entity.getTenantId() == null ? 0L : entity.getTenantId());
  }

  /** 计算 SHA-256 十六进制哈希。 */
  static String sha256Hex(String value) {
    try {
      MessageDigest digest = MessageDigest.getInstance("SHA-256");
      return HexFormat.of().formatHex(digest.digest(value.getBytes(StandardCharsets.UTF_8)));
    } catch (NoSuchAlgorithmException ex) {
      throw new IllegalStateException("JDK 缺少 SHA-256 算法", ex);
    }
  }

  private static String randomHex(int byteLength) {
    byte[] bytes = new byte[byteLength];
    RANDOM.nextBytes(bytes);
    return HexFormat.of().formatHex(bytes);
  }
}
