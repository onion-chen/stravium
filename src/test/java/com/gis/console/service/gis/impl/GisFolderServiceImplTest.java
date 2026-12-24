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
import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisFolderMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;

class GisFolderServiceImplTest {

  @BeforeAll
  static void initMybatisPlusCache() {
    TableInfoHelper.initTableInfo(
        new MapperBuilderAssistant(new MybatisConfiguration(), ""), GisFolder.class);
  }

  private static GisFolder folder(
      Long id, String scope, Long parentId, String name, String path, int depth, int sortOrder) {
    GisFolder f = new GisFolder();
    f.setId(id);
    f.setTenantId(0L);
    f.setScope(scope);
    f.setParentId(parentId);
    f.setName(name);
    f.setPath(path);
    f.setDepth(depth);
    f.setSortOrder(sortOrder);
    return f;
  }

  @Test
  void buildsFolderTreeAndRollsUpCounts() {
    GisFolderMapper folderMapper = mock(GisFolderMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);

    GisFolder root = folder(1L, "dataset", null, "华北项目", "/1/", 1, 0);
    GisFolder child = folder(2L, "dataset", 1L, "2026批次", "/1/2/", 2, 0);
    GisFolder grandChild = folder(3L, "dataset", 2L, "无人机航拍", "/1/2/3/", 3, 0);

    when(folderMapper.selectList(any())).thenReturn(List.of(root, child, grandChild));
    when(folderMapper.countDatasetsByFolder(0L))
        .thenReturn(
            List.of(
                new GisFolderMapper.FolderCountRow(null, 4L),
                new GisFolderMapper.FolderCountRow(1L, 2L),
                new GisFolderMapper.FolderCountRow(3L, 5L)));

    GisFolderServiceImpl service =
        new GisFolderServiceImpl(folderMapper, datasetMapper, layerMapper);
    GisFolderTreeResponse resp = service.getTree("dataset");

    assertThat(resp.scope()).isEqualTo("dataset");
    assertThat(resp.totalCount()).isEqualTo(11L);
    assertThat(resp.uncategorizedCount()).isEqualTo(4L);
    assertThat(resp.tree()).hasSize(1);
    assertThat(resp.tree().getFirst().itemCount()).isEqualTo(2L);
    assertThat(resp.tree().getFirst().totalItemCount()).isEqualTo(7L);
    assertThat(resp.tree().getFirst().children()).hasSize(1);
    assertThat(resp.tree().getFirst().children().getFirst().itemCount()).isEqualTo(0L);
    assertThat(resp.tree().getFirst().children().getFirst().totalItemCount()).isEqualTo(5L);
  }

  @Test
  void createsRootAndChildFoldersAndEnforcesValidation() {
    GisFolderMapper folderMapper = mock(GisFolderMapper.class);
    GisFolderServiceImpl service =
        new GisFolderServiceImpl(
            folderMapper, mock(GisDatasetMapper.class), mock(GisLayerMapper.class));

    when(folderMapper.selectCount(any())).thenReturn(0L);
    when(folderMapper.insert(any(GisFolder.class)))
        .thenAnswer(inv -> {
          GisFolder f = inv.getArgument(0);
          f.setId(f.getParentId() == null ? 10L : 11L);
          return 1;
        });

    GisFolderView root = service.create(new GisFolderCreateRequest("dataset", null, "基础底图", 1));
    assertThat(root.id()).isEqualTo(10L);
    assertThat(root.path()).isEqualTo("/10/");
    assertThat(root.depth()).isEqualTo(1);

    GisFolder parent = folder(10L, "dataset", null, "基础底图", "/10/", 1, 1);
    when(folderMapper.selectById(10L)).thenReturn(parent);
    GisFolderView child = service.create(new GisFolderCreateRequest("dataset", 10L, "省界", 0));
    assertThat(child.id()).isEqualTo(11L);
    assertThat(child.path()).isEqualTo("/10/11/");
    assertThat(child.depth()).isEqualTo(2);

    // 非法分隔符
    assertThatThrownBy(() -> service.create(new GisFolderCreateRequest("dataset", null, "a/b", 0)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    // 跨 scope 创建
    assertThatThrownBy(() -> service.create(new GisFolderCreateRequest("layer", 10L, "图层", 0)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    // 同级重名
    when(folderMapper.selectCount(any())).thenReturn(1L);
    assertThatThrownBy(() -> service.create(new GisFolderCreateRequest("dataset", null, "基础底图", 0)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.CONFLICT);

    // 超 8 层深度限制
    when(folderMapper.selectCount(any())).thenReturn(0L);
    GisFolder deep = folder(99L, "dataset", 98L, "L8", "/1/2/3/4/5/6/7/99/", 8, 0);
    when(folderMapper.selectById(99L)).thenReturn(deep);
    assertThatThrownBy(() -> service.create(new GisFolderCreateRequest("dataset", 99L, "L9", 0)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);
  }

  @Test
  void movesFolderUpdatesSubtreeAndPreventsCycles() {
    GisFolderMapper folderMapper = mock(GisFolderMapper.class);
    GisFolderServiceImpl service =
        new GisFolderServiceImpl(
            folderMapper, mock(GisDatasetMapper.class), mock(GisLayerMapper.class));

    GisFolder nodeA = folder(1L, "dataset", null, "A", "/1/", 1, 0);
    GisFolder nodeB = folder(2L, "dataset", 1L, "B", "/1/2/", 2, 0);
    GisFolder target = folder(3L, "dataset", null, "C", "/3/", 1, 0);

    when(folderMapper.selectById(1L)).thenReturn(nodeA);
    when(folderMapper.selectById(2L)).thenReturn(nodeB);
    when(folderMapper.selectById(3L)).thenReturn(target);
    when(folderMapper.selectCount(any())).thenReturn(0L);
    when(folderMapper.selectList(any())).thenReturn(List.of(nodeB));

    // 禁止移入自身
    assertThatThrownBy(() -> service.update(1L, new GisFolderUpdateRequest(null, 1L, false, null)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    // 禁止移入子孙目录
    assertThatThrownBy(() -> service.update(1L, new GisFolderUpdateRequest(null, 2L, false, null)))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.VALIDATION);

    // 合法移动 A 到 C 下（同时应更新 A 和子目录 B）
    GisFolderView moved = service.update(1L, new GisFolderUpdateRequest("A2", 3L, false, 5));
    assertThat(moved.name()).isEqualTo("A2");
    assertThat(moved.parentId()).isEqualTo(3L);
    assertThat(moved.path()).isEqualTo("/3/1/");
    assertThat(moved.depth()).isEqualTo(2);
    assertThat(moved.sortOrder()).isEqualTo(5);
    verify(folderMapper, Mockito.times(2)).update(Mockito.isNull(), any());
  }

  @Test
  void deletesOnlyEmptyFoldersForDatasetAndLayerScopes() {
    GisFolderMapper folderMapper = mock(GisFolderMapper.class);
    GisDatasetMapper datasetMapper = mock(GisDatasetMapper.class);
    GisLayerMapper layerMapper = mock(GisLayerMapper.class);

    GisFolder dsFolder = folder(1L, "dataset", null, "DS", "/1/", 1, 0);
    GisFolder layerFolder = folder(2L, "layer", null, "LY", "/2/", 1, 0);
    when(folderMapper.selectById(1L)).thenReturn(dsFolder);
    when(folderMapper.selectById(2L)).thenReturn(layerFolder);

    GisFolderServiceImpl service =
        new GisFolderServiceImpl(folderMapper, datasetMapper, layerMapper);

    // 存在子文件夹
    when(folderMapper.selectCount(any())).thenReturn(1L);
    assertThatThrownBy(() -> service.delete(1L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.CONFLICT);

    // 存在数据集
    when(folderMapper.selectCount(any())).thenReturn(0L);
    when(datasetMapper.selectCount(any())).thenReturn(2L);
    assertThatThrownBy(() -> service.delete(1L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.CONFLICT);

    // 存在图层
    when(layerMapper.selectCount(any())).thenReturn(1L);
    assertThatThrownBy(() -> service.delete(2L))
        .isInstanceOf(BizException.class)
        .extracting(e -> ((BizException) e).getErrorCode())
        .isEqualTo(ErrorCode.CONFLICT);

    // 空目录删除成功
    when(datasetMapper.selectCount(any())).thenReturn(0L);
    service.delete(1L);
    verify(folderMapper).deleteById(1L);
  }
}
