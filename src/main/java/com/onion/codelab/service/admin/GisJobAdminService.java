package com.onion.codelab.service.admin;

import com.onion.codelab.entity.admin.dto.GisJobCreateRequest;
import com.onion.codelab.entity.admin.vo.GisJobView;
import com.onion.codelab.entity.common.vo.PageResult;

/** 管理端 GIS 异步任务编排业务接口。 */
public interface GisJobAdminService {

  /** 分页查询任务列表。 */
  PageResult<GisJobView> list(int page, int size, String status, String queue, Long datasetId);

  /** 查询单个任务详情。 */
  GisJobView get(Long id);

  /** 提交异步任务：同事务写 gis_jobs 与 gis_outbox。 */
  GisJobView submit(GisJobCreateRequest request);

  /** 重试失败或已取消的任务。 */
  GisJobView retry(Long id);

  /** 取消待执行或运行中的任务。 */
  GisJobView cancel(Long id);
}
