package com.gis.console.service.gis;

import com.gis.console.entity.gis.dto.GisStyleTemplateSaveRequest;
import com.gis.console.entity.gis.vo.GisStyleTemplateView;
import java.util.List;

/** 图层样式模板库服务接口。 */
public interface GisStyleTemplateService {

  List<GisStyleTemplateView> list(String category, String geometryType);

  GisStyleTemplateView create(GisStyleTemplateSaveRequest request);

  GisStyleTemplateView update(Long id, GisStyleTemplateSaveRequest request);

  void delete(Long id);
}
