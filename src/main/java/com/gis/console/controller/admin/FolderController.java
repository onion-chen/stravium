package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import com.gis.console.service.gis.GisFolderService;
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
@RestController
@RequestMapping("/api/v1/admin/folders")
public class FolderController {

  private final GisFolderService folderService;

  public FolderController(GisFolderService folderService) {
    this.folderService = folderService;
  }

  @GetMapping("/tree")
  public ApiResponse<GisFolderTreeResponse> tree(@RequestParam String scope) {
    return ApiResponse.ok(folderService.getTree(scope));
  }

  @PostMapping
  public ApiResponse<GisFolderView> create(@Valid @RequestBody GisFolderCreateRequest request) {
    return ApiResponse.ok(folderService.create(request));
  }

  @PatchMapping("/{id}")
  public ApiResponse<GisFolderView> update(
      @PathVariable Long id, @Valid @RequestBody GisFolderUpdateRequest request) {
    return ApiResponse.ok(folderService.update(id, request));
  }

  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    folderService.delete(id);
    return ApiResponse.ok(null);
  }
}
