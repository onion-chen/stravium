package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.ToolboxJobCreateRequest;
import com.gis.console.entity.gis.vo.ToolboxJobView;
import com.gis.console.entity.gis.vo.ToolboxToolView;
import java.util.List;

/** 数据处理工具箱任务编排服务。 */
public interface ToolboxService {

  /** 查询全部支持的开源工具箱工具定义。 */
  List<ToolboxToolView> listTools();

  /** 分页查询工具箱任务记录。 */
  PageResult<ToolboxJobView> listJobs(
      int page, int size, String toolType, String status, String keyword);

  /** 查询单个工具箱任务详情。 */
  ToolboxJobView getJob(Long id);

  /** 提交工具箱异步处理任务。 */
  ToolboxJobView submitJob(ToolboxJobCreateRequest request);

  /** 重试失败或已取消的工具箱任务。 */
  ToolboxJobView retryJob(Long id);

  /** 取消待执行或运行中的工具箱任务。 */
  ToolboxJobView cancelJob(Long id);
}
