package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.CrsOptionView;
import com.gis.console.service.gis.CrsCatalog;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端标准坐标系（CRS）只读目录接口，供数据工坊重投影等选择器查询。 */
@RestController
@RequestMapping("/api/v1/admin/crs")
public class CrsController {

  @GetMapping
  public ApiResponse<List<CrsOptionView>> list(
      @RequestParam(required = false) String q,
      @RequestParam(required = false) String type,
      @RequestParam(required = false) String group) {
    return ApiResponse.ok(CrsCatalog.search(q, type, group));
  }
}
