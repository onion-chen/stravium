package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import com.gis.console.service.gis.GisFolderService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端逻辑文件夹接口：数据集与图层共用一套目录树，通过 scope 区分 dataset / layer。 */
@Tag(name = "逻辑文件夹管理", description = "管理数据集与图层的目录树")
@RestController
@RequestMapping("/api/v1/admin/folders")
public class FolderController {

  private final GisFolderService folderService;

  public FolderController(GisFolderService folderService) {
    this.folderService = folderService;
  }

  @Operation(summary = "获取目录树")
  @GetMapping("/tree")
  public ApiResponse<GisFolderTreeResponse> tree(
      @Parameter(description = "目录作用域：dataset 数据集目录或 layer 图层目录") @RequestParam String scope) {
    return ApiResponse.ok(folderService.getTree(scope));
  }

  @Operation(summary = "新建文件夹")
  @PostMapping
  public ApiResponse<GisFolderView> create(@Valid @RequestBody GisFolderCreateRequest request) {
    return ApiResponse.ok(folderService.create(request));
  }

  @Operation(summary = "重命名或移动文件夹")
  @PatchMapping("/{id}")
  public ApiResponse<GisFolderView> update(
      @Parameter(description = "文件夹 ID") @PathVariable Long id,
      @Parameter(description = "目录作用域（可选）：dataset 数据集目录或 layer 图层目录")
          @RequestParam(required = false)
          String scope,
      @Valid @RequestBody GisFolderUpdateRequest request) {
    return ApiResponse.ok(folderService.update(id, scope, request));
  }

  @Operation(summary = "删除文件夹")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(
      @Parameter(description = "文件夹 ID") @PathVariable Long id,
      @Parameter(description = "目录作用域（可选）：dataset 数据集目录或 layer 图层目录")
          @RequestParam(required = false)
          String scope) {
    folderService.delete(id, scope);
    return ApiResponse.ok(null);
  }
}
