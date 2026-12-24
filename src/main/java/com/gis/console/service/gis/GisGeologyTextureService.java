package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisGeologyTextureUpdateRequest;
import com.gis.console.entity.gis.vo.GisGeologyTextureView;
import org.springframework.web.multipart.MultipartFile;

/** 地质岩性贴图素材库服务接口。 */
public interface GisGeologyTextureService {

  PageResult<GisGeologyTextureView> list(
      int page, int size, String lithologyCode, String textureType, String q);

  GisGeologyTextureView create(
      String code,
      String name,
      String lithologyCode,
      String textureType,
      Double defaultUvScale,
      String svgPattern,
      MultipartFile file);

  GisGeologyTextureView update(
      Long id, GisGeologyTextureUpdateRequest request, MultipartFile optionalFile);

  void delete(Long id);
}
