package com.gis.console.service.gis;

import com.gis.console.entity.gis.dto.ToolboxSettingUpdateRequest;
import com.gis.console.entity.gis.vo.ToolboxBrowseView;
import com.gis.console.entity.gis.vo.ToolboxCrsInspectView;
import com.gis.console.entity.gis.vo.ToolboxFileEntryView;
import com.gis.console.entity.gis.vo.ToolboxSettingView;
import java.nio.file.Path;
import java.util.List;

/** 数据处理工具箱工作目录配置、安全校验与受控文件浏览服务。 */
public interface ToolboxWorkspaceService {

  /** 获取当前租户的数据工作目录配置与标准子目录状态。 */
  ToolboxSettingView getSettings();

  /** 更新数据工作目录配置并按需初始化标准子目录树。 */
  ToolboxSettingView updateSettings(ToolboxSettingUpdateRequest request);

  /** 浏览当前数据工作目录内的指定相对路径。 */
  ToolboxBrowseView browse(String relativePath, boolean onlyDirs);

  /** 在当前数据工作目录内新建子目录。 */
  ToolboxFileEntryView mkdir(String relativePath);

  /** 探测当前数据工作目录内指定影像文件或目录的原始坐标系。 */
  ToolboxCrsInspectView inspectRasterCrs(List<String> relativePaths);

  /** 获取当前已校验且规范化的数据工作根目录绝对路径。 */
  Path currentDataDir();

  /** 校验输入路径在数据工作目录内且真实存在，返回规范化绝对路径。 */
  Path resolveAndValidateInput(Path dataDir, String relativePath);

  /** 在 outputs/&lt;outputCategory&gt;/ 下分配并创建任务专属输出目录，返回相对路径（正斜杠）。 */
  String allocateOutputDir(
      Path dataDir, String outputCategory, String taskName, Long jobId, String customSubdir);

  /** 将相对于数据工作目录的路径转换为标准展示路径（若为空返回 null）。 */
  String toFullPath(Path dataDir, String relativePath);
}
