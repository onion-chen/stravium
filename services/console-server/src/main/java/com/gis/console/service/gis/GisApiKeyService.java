package com.gis.console.service.gis;

import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.vo.GisApiKeyCreatedView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceTreeResponse;
import com.gis.console.entity.gis.vo.GisApiKeyView;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/** API Key 管理、服务树与权限校验服务接口。 */
public interface GisApiKeyService {

  /** 已通过有效性校验的 API Key 授权上下文。 */
  record ResolvedApiKey(
      Long id, Long tenantId, boolean allLayers, Set<Long> layerIds, Set<Long> folderIds) {}

  List<GisApiKeyView> list();

  GisApiKeyView get(Long id);

  GisApiKeyCreatedView create(GisApiKeyCreateRequest request);

  GisApiKeyView update(Long id, GisApiKeyUpdateRequest request);

  void revoke(Long id);

  GisApiKeyServiceTreeResponse getServiceTree();

  Optional<ResolvedApiKey> verify(String rawKey);

  Optional<Long> verifyAndGetTenantId(String rawKey);

  boolean isLayerAuthorized(ResolvedApiKey key, GisLayer layer);

  Set<Long> resolveAuthorizedFolderIds(ResolvedApiKey key);
}
