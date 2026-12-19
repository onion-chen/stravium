package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.GisLayerSaveRequest;
import com.onion.codelab.entity.admin.vo.GisLayerAdminView;
import com.onion.codelab.entity.common.vo.PageResult;

/** 管理端 GIS 图层发布与样式管理接口。 */
public interface GisLayerAdminService {

  /** 分页查询全部图层。 */
  PageResult<GisLayerAdminView> list(int page, int size, String visibility, Boolean enabled);

  /** 查询图层详情。 */
  GisLayerAdminView get(Long id);

  /** 新建发布图层（仅允许基于 ready 状态的数据集）。 */
  GisLayerAdminView create(GisLayerSaveRequest request);

  /** 更新图层配置；若提供新样式则生成 Mapnik XML 写 RustFS 并原子递增 styleVersion。 */
  GisLayerAdminView update(Long id, GisLayerSaveRequest request);

  /** 删除图层。 */
  void delete(Long id);
}
