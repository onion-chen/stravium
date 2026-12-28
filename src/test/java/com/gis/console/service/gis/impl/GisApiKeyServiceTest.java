package com.gis.console.service.gis.impl;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisApiKey;
import com.gis.console.entity.gis.GisApiKeyFolder;
import com.gis.console.entity.gis.GisApiKeyLayer;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.GisServiceFolder;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.vo.GisApiKeyCreatedView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceTreeResponse;
import com.gis.console.entity.gis.vo.GisApiKeyView;
import com.gis.console.mapper.gis.GisApiKeyFolderMapper;
import com.gis.console.mapper.gis.GisApiKeyLayerMapper;
import com.gis.console.mapper.gis.GisApiKeyMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.mapper.gis.GisServiceFolderMapper;
import com.gis.console.service.gis.GisApiKeyService.ResolvedApiKey;
import com.gis.console.service.gis.GisFolderService;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

class GisApiKeyServiceTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
    TableInfoHelper.initTableInfo(assistant, GisApiKey.class);
    TableInfoHelper.initTableInfo(assistant, GisApiKeyLayer.class);
    TableInfoHelper.initTableInfo(assistant, GisApiKeyFolder.class);
    TableInfoHelper.initTableInfo(assistant, GisLayer.class);
    TableInfoHelper.initTableInfo(assistant, GisServiceFolder.class);
  }

  private static GisLayer layer(Long id, Long tenantId, Long folderId, String slug, String name) {
    GisLayer l = new GisLayer();
    l.setId(id);
    l.setTenantId(tenantId);
    l.setFolderId(folderId);
    l.setSlug(slug);
    l.setName(name);
    l.setServiceType("wms_wmts");
    l.setVisibility("private");
    l.setEnabled(true);
    return l;
  }

  private static GisServiceFolder folder(
      Long id, Long parentId, String name, String path, int depth) {
    GisServiceFolder f = new GisServiceFolder();
    f.setId(id);
    f.setTenantId(0L);
    f.setParentId(parentId);
    f.setName(name);
    f.setPath(path);
    f.setDepth(depth);
    f.setSortOrder(0);
    return f;
  }

  @Test
  void createsHashedKeyWithBindingsAndVerifiesActiveRevokedAndExpiredStates() {
    GisApiKeyMapper keyMapper = mock(GisApiKeyMapper.class);
    GisApiKeyLayerMapper keyLayerMapper = mock(GisApiKeyLayerMapper.class);
    GisApiKeyFolderMapper keyFolderMapper = mock(GisApiKeyFolderMapper.class);
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisServiceFolderMapper folderMapper = mock(GisServiceFolderMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);

    AtomicReference<GisApiKey> stored = new AtomicReference<>();
    List<GisApiKeyLayer> storedLayers = new ArrayList<>();
    List<GisApiKeyFolder> storedFolders = new ArrayList<>();

    when(keyMapper.insert(any(GisApiKey.class)))
        .thenAnswer(inv -> {
          GisApiKey entity = inv.getArgument(0);
          entity.setId(42L);
          stored.set(entity);
          return 1;
        });
    when(keyMapper.selectOne(any())).thenAnswer(inv -> stored.get());
    when(keyLayerMapper.insert(any(GisApiKeyLayer.class)))
        .thenAnswer(inv -> {
          storedLayers.add(inv.getArgument(0));
          return 1;
        });
    when(keyFolderMapper.insert(any(GisApiKeyFolder.class)))
        .thenAnswer(inv -> {
          storedFolders.add(inv.getArgument(0));
          return 1;
        });
    when(keyLayerMapper.selectList(any())).thenAnswer(inv -> storedLayers);
    when(keyFolderMapper.selectList(any())).thenAnswer(inv -> storedFolders);
    when(folderService.validateFolderId(10L, "layer")).thenReturn(10L);
    when(layerMapper.selectByIds(List.of(100L)))
        .thenReturn(List.of(layer(100L, 0L, null, "l100", "图层100")));

    GisApiKeyServiceImpl service =
        new GisApiKeyServiceImpl(
            keyMapper, keyLayerMapper, keyFolderMapper, layerMapper, folderMapper, folderService);

    GisApiKeyCreatedView created =
        service.create(
            new GisApiKeyCreateRequest(
                "QGIS 桌面端",
                "ogc:read",
                OffsetDateTime.now().plusDays(1),
                false,
                List.of(100L),
                List.of(10L)));

    assertThat(created.plainKey()).startsWith(created.keyPrefix() + "_");
    assertThat(created.allLayers()).isFalse();
    assertThat(created.layerIds()).containsExactly(100L);
    assertThat(created.folderIds()).containsExactly(10L);
    assertThat(stored.get().getKeyHash()).isNotEqualTo(created.plainKey());
    assertThat(stored.get().getKeyHash())
        .isEqualTo(GisApiKeyServiceImpl.sha256Hex(created.plainKey()));
    assertThat(storedLayers).hasSize(1);
    assertThat(storedFolders).hasSize(1);

    ResolvedApiKey verified = service.verify(created.plainKey()).orElseThrow();
    assertThat(verified.tenantId()).isEqualTo(0L);
    assertThat(verified.allLayers()).isFalse();
    assertThat(verified.layerIds()).containsExactly(100L);
    assertThat(verified.folderIds()).containsExactly(10L);
    assertThat(service.verifyAndGetTenantId(created.plainKey())).contains(0L);

    stored.get().setExpiresAt(OffsetDateTime.now().minusMinutes(1));
    assertThat(service.verifyAndGetTenantId(created.plainKey())).isEmpty();

    stored.get().setExpiresAt(OffsetDateTime.now().plusDays(1));
    stored.get().setRevoked(true);
    assertThat(service.verifyAndGetTenantId(created.plainKey())).isEmpty();
  }

  @Test
  void allowsCreateWithEmptySelectionForPublicOnlyAccess() {
    GisApiKeyMapper keyMapper = mock(GisApiKeyMapper.class);
    GisApiKeyLayerMapper keyLayerMapper = mock(GisApiKeyLayerMapper.class);
    GisApiKeyFolderMapper keyFolderMapper = mock(GisApiKeyFolderMapper.class);

    when(keyMapper.insert(any(GisApiKey.class)))
        .thenAnswer(inv -> {
          GisApiKey entity = inv.getArgument(0);
          entity.setId(88L);
          return 1;
        });

    GisApiKeyServiceImpl service =
        new GisApiKeyServiceImpl(
            keyMapper,
            keyLayerMapper,
            keyFolderMapper,
            mock(GisLayerMapper.class),
            mock(GisServiceFolderMapper.class),
            mock(GisFolderService.class));

    GisApiKeyCreatedView created =
        service.create(
            new GisApiKeyCreateRequest("仅公开密钥", "ogc:read", null, false, List.of(), null));

    assertThat(created.id()).isEqualTo(88L);
    assertThat(created.allLayers()).isFalse();
    assertThat(created.layerIds()).isEmpty();
    assertThat(created.folderIds()).isEmpty();
    verify(keyLayerMapper, org.mockito.Mockito.never()).insert(any(GisApiKeyLayer.class));
    verify(keyFolderMapper, org.mockito.Mockito.never()).insert(any(GisApiKeyFolder.class));
  }

  @Test
  void authorizesLayersByAllLayersDirectIdFolderSubtreeAndRejectsOthersOrCrossTenant() {
    GisServiceFolderMapper folderMapper = mock(GisServiceFolderMapper.class);
    GisServiceFolder root = folder(10L, null, "基础底图", "/10/", 1);
    GisServiceFolder child = folder(11L, 10L, "影像专题", "/10/11/", 2);
    GisServiceFolder other = folder(20L, null, "私有项目", "/20/", 1);

    when(folderMapper.selectById(11L)).thenReturn(child);
    when(folderMapper.selectById(20L)).thenReturn(other);
    when(folderMapper.selectByIds(Set.of(10L))).thenReturn(List.of(root));

    GisApiKeyServiceImpl service =
        new GisApiKeyServiceImpl(
            mock(GisApiKeyMapper.class),
            mock(GisApiKeyLayerMapper.class),
            mock(GisApiKeyFolderMapper.class),
            mock(GisLayerMapper.class),
            folderMapper,
            mock(GisFolderService.class));

    ResolvedApiKey scopedKey = new ResolvedApiKey(1L, 0L, false, Set.of(100L), Set.of(10L));
    assertThat(service.isLayerAuthorized(scopedKey, layer(100L, 0L, null, "l100", "直授"))).isTrue();
    assertThat(service.isLayerAuthorized(scopedKey, layer(101L, 0L, 10L, "l101", "根目录"))).isTrue();
    assertThat(service.isLayerAuthorized(scopedKey, layer(102L, 0L, 11L, "l102", "子目录"))).isTrue();
    assertThat(service.isLayerAuthorized(scopedKey, layer(103L, 0L, 20L, "l103", "其他目录")))
        .isFalse();
    assertThat(service.isLayerAuthorized(scopedKey, layer(100L, 9L, null, "l100x", "跨租户")))
        .isFalse();

    GisLayer publicOther = layer(104L, 0L, 20L, "l104-pub", "公开图层");
    publicOther.setVisibility("public");
    GisLayer publicCrossTenant = layer(105L, 9L, 20L, "l105-pub", "跨租户公开图层");
    publicCrossTenant.setVisibility("public");
    assertThat(service.isLayerAuthorized(scopedKey, publicOther)).isTrue();
    assertThat(service.isLayerAuthorized(scopedKey, publicCrossTenant)).isFalse();

    ResolvedApiKey emptyScopedKey = new ResolvedApiKey(3L, 0L, false, Set.of(), Set.of());
    assertThat(service.isLayerAuthorized(emptyScopedKey, publicOther)).isTrue();
    assertThat(service.isLayerAuthorized(emptyScopedKey, publicCrossTenant)).isFalse();
    assertThat(service.isLayerAuthorized(emptyScopedKey, layer(103L, 0L, 20L, "l103", "私有图层")))
        .isFalse();

    ResolvedApiKey allKey = new ResolvedApiKey(2L, 0L, true, Set.of(), Set.of());
    assertThat(service.isLayerAuthorized(allKey, layer(103L, 0L, 20L, "l103", "全部授权"))).isTrue();
    assertThat(service.isLayerAuthorized(allKey, layer(103L, 9L, 20L, "l103x", "跨租户"))).isFalse();
  }

  @Test
  void updateReplacesBindingsAndRejectsRevokedKey() {
    GisApiKeyMapper keyMapper = mock(GisApiKeyMapper.class);
    GisApiKeyLayerMapper keyLayerMapper = mock(GisApiKeyLayerMapper.class);
    GisApiKeyFolderMapper keyFolderMapper = mock(GisApiKeyFolderMapper.class);
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisServiceFolderMapper folderMapper = mock(GisServiceFolderMapper.class);
    GisFolderService folderService = mock(GisFolderService.class);

    GisApiKey existing = new GisApiKey();
    existing.setId(7L);
    existing.setTenantId(0L);
    existing.setName("旧名称");
    existing.setKeyPrefix("gis_abcd");
    existing.setScopes("ogc:read");
    existing.setAllLayers(true);
    existing.setRevoked(false);

    when(keyMapper.selectById(7L)).thenReturn(existing);
    when(keyMapper.update(org.mockito.Mockito.isNull(), any())).thenReturn(1);
    when(folderService.validateFolderId(10L, "layer")).thenReturn(10L);
    when(layerMapper.selectByIds(List.of(100L)))
        .thenReturn(List.of(layer(100L, 0L, null, "l100", "图层100")));
    GisLayer publicInFolder = layer(101L, 0L, 11L, "l101", "子目录公开图层");
    publicInFolder.setVisibility("public");
    GisLayer publicOutside = layer(103L, 0L, 20L, "l103", "目录外公开图层");
    publicOutside.setVisibility("public");
    when(layerMapper.selectList(any()))
        .thenReturn(
            List.of(
                layer(100L, 0L, null, "l100", "图层100"),
                publicInFolder,
                layer(102L, 0L, 20L, "l102", "未授权私有图层"),
                publicOutside));
    when(folderMapper.selectList(any()))
        .thenReturn(
            List.of(
                folder(10L, null, "基础底图", "/10/", 1),
                folder(11L, 10L, "影像专题", "/10/11/", 2),
                folder(20L, null, "其他", "/20/", 1)));

    GisApiKeyServiceImpl service =
        new GisApiKeyServiceImpl(
            keyMapper, keyLayerMapper, keyFolderMapper, layerMapper, folderMapper, folderService);

    GisApiKeyView updated =
        service.update(
            7L,
            new GisApiKeyUpdateRequest(
                "新名称", "tiles:read", null, false, List.of(100L), List.of(10L)));

    assertThat(updated.name()).isEqualTo("新名称");
    assertThat(updated.scopes()).isEqualTo("tiles:read");
    assertThat(updated.allLayers()).isFalse();
    assertThat(updated.layerIds()).containsExactly(100L);
    assertThat(updated.folderIds()).containsExactly(10L);
    assertThat(updated.authorizedLayerCount()).isEqualTo(3);
    verify(keyLayerMapper).delete(any());
    verify(keyFolderMapper).delete(any());
    verify(keyLayerMapper).insert(any(GisApiKeyLayer.class));
    verify(keyFolderMapper).insert(any(GisApiKeyFolder.class));

    existing.setRevoked(true);
    assertThatThrownBy(() ->
            service.update(
                7L, new GisApiKeyUpdateRequest("再改", "ogc:read", null, true, null, null)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.CONFLICT);
  }

  @Test
  void buildsServiceTreeWithFoldersAndUncategorizedLayers() {
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);
    GisServiceFolderMapper folderMapper = mock(GisServiceFolderMapper.class);

    when(folderMapper.selectList(any()))
        .thenReturn(
            List.of(folder(10L, null, "基础底图", "/10/", 1), folder(11L, 10L, "卫星影像", "/10/11/", 2)));
    when(layerMapper.selectList(any()))
        .thenReturn(
            List.of(
                layer(1L, 0L, 10L, "vec-base", "矢量底图"),
                layer(2L, 0L, 11L, "sat-2026", "2026 影像"),
                layer(3L, 0L, null, "free-layer", "未分类图层")));

    GisApiKeyServiceImpl service =
        new GisApiKeyServiceImpl(
            mock(GisApiKeyMapper.class),
            mock(GisApiKeyLayerMapper.class),
            mock(GisApiKeyFolderMapper.class),
            layerMapper,
            folderMapper,
            mock(GisFolderService.class));

    GisApiKeyServiceTreeResponse tree = service.getServiceTree();
    assertThat(tree.totalLayerCount()).isEqualTo(3);
    assertThat(tree.folders()).hasSize(1);
    assertThat(tree.folders().getFirst().name()).isEqualTo("基础底图");
    assertThat(tree.folders().getFirst().layers()).extracting("id").containsExactly(1L);
    assertThat(tree.folders().getFirst().children()).hasSize(1);
    assertThat(tree.folders().getFirst().children().getFirst().layers())
        .extracting("id")
        .containsExactly(2L);
    assertThat(tree.uncategorizedLayers()).extracting("id").containsExactly(3L);
  }
}
