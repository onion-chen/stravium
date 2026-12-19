package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.GisApiKeyCreateRequest;
import com.onion.codelab.entity.admin.vo.GisApiKeyCreatedView;
import com.onion.codelab.entity.admin.vo.GisApiKeyView;
import java.util.List;
import java.util.Optional;

/** 管理端 API Key 签发、吊销与校验接口。 */
public interface GisApiKeyAdminService {

  /** 列出全部 API Key（不含明文与哈希）。 */
  List<GisApiKeyView> list();

  /** 签发新的 API Key，明文仅本次返回。 */
  GisApiKeyCreatedView create(GisApiKeyCreateRequest request);

  /** 吊销指定 API Key。 */
  void revoke(Long id);

  /** 校验明文 API Key：有效（未吊销且未过期）时返回对应 tenantId。 */
  Optional<Long> verifyAndGetTenantId(String rawKey);
}
