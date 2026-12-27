package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisGeologyTextureUpdateRequest;
import com.gis.console.entity.gis.vo.GisGeologyTextureView;
import com.gis.console.service.gis.GisGeologyTextureService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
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
      @Parameter(description = "页码，从 1 开始，默认 1") @RequestParam(defaultValue = "1") int page,
      @Parameter(description = "每页条数，默认 50") @RequestParam(defaultValue = "50") int size,
      @Parameter(description = "按岩性编码筛选") @RequestParam(required = false) String lithologyCode,
      @Parameter(description = "按贴图类型筛选：color_texture 彩色纹理或 pattern_mask 花纹蒙版")
          @RequestParam(required = false)
          String textureType,
      @Parameter(description = "按贴图名称或编码关键字搜索") @RequestParam(required = false) String q) {
    return ApiResponse.ok(textureService.list(page, size, lithologyCode, textureType, q));
  }

  @Operation(summary = "上传新建岩性贴图")
  @PostMapping(consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GisGeologyTextureView> create(
      @Parameter(description = "贴图唯一编码") @RequestParam("code") String code,
      @Parameter(description = "贴图显示名称") @RequestParam("name") String name,
      @Parameter(description = "所属岩性编码") @RequestParam("lithologyCode") String lithologyCode,
      @Parameter(description = "贴图类型：color_texture 或 pattern_mask，默认 pattern_mask")
          @RequestParam(value = "textureType", defaultValue = "pattern_mask")
          String textureType,
      @Parameter(description = "默认平铺缩放比例，大于 0")
          @RequestParam(value = "defaultUvScale", required = false)
          Double defaultUvScale,
      @Parameter(description = "内置 SVG 花纹定义，与上传图片二选一")
          @RequestParam(value = "svgPattern", required = false)
          String svgPattern,
      @Parameter(description = "贴图图片文件，支持 png/webp/jpg/svg")
          @RequestParam(value = "file", required = false)
          MultipartFile file) {
    return ApiResponse.ok(
        textureService.create(
            code, name, lithologyCode, textureType, defaultUvScale, svgPattern, file));
  }

  @Operation(summary = "更新岩性贴图")
  @PutMapping(value = "/{id}", consumes = MediaType.APPLICATION_JSON_VALUE)
  public ApiResponse<GisGeologyTextureView> updateJson(
      @Parameter(description = "岩性贴图 ID") @PathVariable Long id,
      @Valid @RequestBody GisGeologyTextureUpdateRequest request) {
    return ApiResponse.ok(textureService.update(id, request, null));
  }

  @Operation(summary = "更新岩性贴图")
  @PutMapping(value = "/{id}", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GisGeologyTextureView> updateMultipart(
      @Parameter(description = "岩性贴图 ID") @PathVariable Long id,
      @Parameter(description = "贴图显示名称") @RequestParam(value = "name", required = false)
          String name,
      @Parameter(description = "所属岩性编码") @RequestParam(value = "lithologyCode", required = false)
          String lithologyCode,
      @Parameter(description = "贴图类型：color_texture 或 pattern_mask")
          @RequestParam(value = "textureType", required = false)
          String textureType,
      @Parameter(description = "默认平铺缩放比例，大于 0")
          @RequestParam(value = "defaultUvScale", required = false)
          Double defaultUvScale,
      @Parameter(description = "内置 SVG 花纹定义") @RequestParam(value = "svgPattern", required = false)
          String svgPattern,
      @Parameter(description = "替换用的贴图图片文件，支持 png/webp/jpg/svg")
          @RequestParam(value = "file", required = false)
          MultipartFile file) {
    GisGeologyTextureUpdateRequest req =
        new GisGeologyTextureUpdateRequest(
            name, lithologyCode, textureType, defaultUvScale, svgPattern);
    return ApiResponse.ok(textureService.update(id, req, file));
  }

  @Operation(summary = "删除岩性贴图")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@Parameter(description = "岩性贴图 ID") @PathVariable Long id) {
    textureService.delete(id);
    return ApiResponse.ok(null);
  }
}
