package com.onion.codelab.service.admin.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.onion.codelab.entity.admin.GisApiKey;
import com.onion.codelab.entity.admin.dto.GisApiKeyCreateRequest;
import com.onion.codelab.entity.admin.vo.GisApiKeyCreatedView;
import com.onion.codelab.mapper.admin.GisApiKeyMapper;
import java.time.OffsetDateTime;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class GisApiKeyServiceTest {

  @Test
  void createsHashedKeyAndVerifiesActiveRevokedAndExpiredStates() {
    GisApiKeyMapper mapper = mock(GisApiKeyMapper.class);
    AtomicReference<GisApiKey> stored = new AtomicReference<>();
    when(mapper.insert(any(GisApiKey.class)))
        .thenAnswer(inv -> {
          GisApiKey entity = inv.getArgument(0);
          entity.setId(42L);
          stored.set(entity);
          return 1;
        });
    when(mapper.selectOne(any())).thenAnswer(inv -> stored.get());

    GisApiKeyAdminServiceImpl service = new GisApiKeyAdminServiceImpl(mapper);
    GisApiKeyCreatedView created =
        service.create(
            new GisApiKeyCreateRequest("QGIS 桌面端", "ogc:read", OffsetDateTime.now().plusDays(1)));

    assertThat(created.plainKey()).startsWith(created.keyPrefix() + "_");
    // 数据库中只保存 SHA-256 哈希，不保存明文
    assertThat(stored.get().getKeyHash()).isNotEqualTo(created.plainKey());
    assertThat(stored.get().getKeyHash())
        .isEqualTo(GisApiKeyAdminServiceImpl.sha256Hex(created.plainKey()));

    // 有效密钥通过
    assertThat(service.verifyAndGetTenantId(created.plainKey())).contains(0L);

    // 过期密钥拒绝
    stored.get().setExpiresAt(OffsetDateTime.now().minusMinutes(1));
    assertThat(service.verifyAndGetTenantId(created.plainKey())).isEmpty();

    // 吊销密钥拒绝
    stored.get().setExpiresAt(OffsetDateTime.now().plusDays(1));
    stored.get().setRevoked(true);
    assertThat(service.verifyAndGetTenantId(created.plainKey())).isEmpty();
  }
}
