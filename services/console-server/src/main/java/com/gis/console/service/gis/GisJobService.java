package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisJobView;

/** GIS 异步任务编排服务接口。 */
public interface GisJobService {

  PageResult<GisJobView> list(
      int page,
      int size,
      String status,
      String queue,
      Long datasetId,
      String jobType,
      String keyword);

  GisJobView get(Long id);

  GisJobView submit(GisJobCreateRequest request);

  GisJobView retry(Long id);

  GisJobView cancel(Long id);
}
