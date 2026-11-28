package com.onion.codelab.service.open;

import com.onion.codelab.entity.open.vo.LocationItem;
import java.util.List;

/** 公开足迹点业务接口：解析并校验 bbox，转交空间查询。 */
public interface LocationPublicService {

  /**
   * 查询已发布文章的足迹点。
   *
   * @param bbox 视野范围 minLng,minLat,maxLng,maxLat；为空表示返回全部
   * @return 足迹点列表
   */
  List<LocationItem> listPublished(String bbox);
}
