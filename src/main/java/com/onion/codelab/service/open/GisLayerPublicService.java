package com.onion.codelab.service.open;

import com.onion.codelab.entity.open.vo.GisLayerPublicView;
import java.util.List;

/** 公开 GIS 图层目录读接口。 */
public interface GisLayerPublicService {

  /** 返回全部启用且公开的图层列表及瓦片/WMS 模板 URL。 */
  List<GisLayerPublicView> listPublicLayers();
}
