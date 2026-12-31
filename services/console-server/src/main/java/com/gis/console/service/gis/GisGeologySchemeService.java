package com.gis.console.service.gis;

import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import java.util.List;

/** 地质配色与贴图方案服务接口。 */
public interface GisGeologySchemeService {

  List<GisGeologySchemeView> list();

  GisGeologySchemeView get(Long id);

  GisGeologySchemeView create(GisGeologySchemeSaveRequest request);

  GisGeologySchemeView cloneScheme(Long id, String customName);

  GisGeologySchemeView update(Long id, GisGeologySchemeSaveRequest request);

  GisGeologySchemeView setDefault(Long id);

  void delete(Long id);
}
