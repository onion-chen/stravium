package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisGeologyTextureUpdateRequest;
import com.gis.console.entity.gis.vo.GisGeologyTextureView;
import com.gis.console.service.gis.GisGeologyTextureService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

/** 管理端地质岩性贴图库接口。 */
@Tag(name = "地质岩性贴图库", description = "管理三维地质模型使用的岩性贴图素材")
@RestController
@RequestMapping("/api/v1/admin/geology/textures")
public class GeologyTextureController {

  private final GisGeologyTextureService textureService;

  public GeologyTextureController(GisGeologyTextureService textureService) {
    this.textureService = textureService;
  }

  @Operation(summary = "分页查询岩性贴图列表")
  @GetMapping
  public ApiResponse<PageResult<GisGeologyTextureView>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "50") int size,
      @RequestParam(required = false) String lithologyCode,
      @RequestParam(required = false) String textureType,
      @RequestParam(required = false) String q) {
    return ApiResponse.ok(textureService.list(page, size, lithologyCode, textureType, q));
  }

  @Operation(summary = "上传新建岩性贴图")
  @PostMapping(consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GisGeologyTextureView> create(
      @RequestParam("code") String code,
      @RequestParam("name") String name,
      @RequestParam("lithologyCode") String lithologyCode,
      @RequestParam(value = "textureType", defaultValue = "pattern_mask") String textureType,
      @RequestParam(value = "defaultUvScale", required = false) Double defaultUvScale,
      @RequestParam(value = "svgPattern", required = false) String svgPattern,
      @RequestParam(value = "file", required = false) MultipartFile file) {
    return ApiResponse.ok(
        textureService.create(
            code, name, lithologyCode, textureType, defaultUvScale, svgPattern, file));
  }

  @Operation(summary = "更新岩性贴图")
  @PutMapping(value = "/{id}", consumes = MediaType.APPLICATION_JSON_VALUE)
  public ApiResponse<GisGeologyTextureView> updateJson(
      @PathVariable Long id, @Valid @RequestBody GisGeologyTextureUpdateRequest request) {
    return ApiResponse.ok(textureService.update(id, request, null));
  }

  @Operation(summary = "更新岩性贴图")
  @PutMapping(value = "/{id}", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GisGeologyTextureView> updateMultipart(
      @PathVariable Long id,
      @RequestParam(value = "name", required = false) String name,
      @RequestParam(value = "lithologyCode", required = false) String lithologyCode,
      @RequestParam(value = "textureType", required = false) String textureType,
      @RequestParam(value = "defaultUvScale", required = false) Double defaultUvScale,
      @RequestParam(value = "svgPattern", required = false) String svgPattern,
      @RequestParam(value = "file", required = false) MultipartFile file) {
    GisGeologyTextureUpdateRequest req =
        new GisGeologyTextureUpdateRequest(
            name, lithologyCode, textureType, defaultUvScale, svgPattern);
    return ApiResponse.ok(textureService.update(id, req, file));
  }

  @Operation(summary = "删除岩性贴图")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    textureService.delete(id);
    return ApiResponse.ok(null);
  }
}
