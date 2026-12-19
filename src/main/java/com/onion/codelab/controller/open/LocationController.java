package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.open.vo.LocationItem;
import com.onion.codelab.service.open.LocationPublicService;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 公开足迹点接口：可按地图视野范围过滤，本期直接返回列表不做网格聚合。 */
@RestController
@RequestMapping("/api/v1")
public class LocationController {

  private final LocationPublicService locationPublicService;

  public LocationController(LocationPublicService locationPublicService) {
    this.locationPublicService = locationPublicService;
  }

  /** 足迹点列表：bbox=minLng,minLat,maxLng,maxLat，未传则返回全部已发布。 */
  @GetMapping("/locations")
  public ApiResponse<List<LocationItem>> list(@RequestParam(required = false) String bbox) {
    return ApiResponse.ok(locationPublicService.listPublished(bbox));
  }
}
