package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.CrsOptionView;
import com.gis.console.service.gis.CrsCatalog;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端标准坐标系（CRS）只读目录接口，供数据工坊重投影等选择器查询。 */
@Tag(name = "坐标系目录", description = "查询常用地理与投影坐标系")
@RestController
@RequestMapping("/api/v1/admin/crs")
public class CrsController {

  @Operation(summary = "搜索标准坐标系列表")
  @GetMapping
  public ApiResponse<List<CrsOptionView>> list(
      @Parameter(description = "按坐标系名称、别名或 EPSG 编号搜索") @RequestParam(required = false) String q,
      @Parameter(description = "按坐标系类型筛选，如 geographic 地理坐标系、projected 投影坐标系")
          @RequestParam(required = false)
          String type,
      @Parameter(description = "按分组筛选，如 cgcs2000、wgs84、web_mercator")
          @RequestParam(required = false)
          String group) {
    return ApiResponse.ok(CrsCatalog.search(q, type, group));
  }
}
