import type { AxiosRequestConfig } from 'axios'
import { http } from '@/utils/http'
import type { PageResult } from '@/types/api'
import type {
  ToolboxBrowse,
  ToolboxCrsInspectView,
  ToolboxFileEntry,
  ToolboxJob,
  ToolboxJobCreateRequest,
  ToolboxJobListQuery,
  ToolboxSetting,
  ToolboxSettingUpdateRequest,
  ToolboxTool,
} from '@/types/toolbox'

/** 获取数据工坊全部工具定义（6 组 17 类单职责工具）。 */
export function listToolboxTools(config?: AxiosRequestConfig): Promise<ToolboxTool[]> {
  return http.get<ToolboxTool[]>('/api/v1/admin/toolbox/tools', config)
}

/** 获取当前数据工作目录配置。 */
export function getToolboxSettings(config?: AxiosRequestConfig): Promise<ToolboxSetting> {
  return http.get<ToolboxSetting>('/api/v1/admin/toolbox/settings', config)
}

/** 更新数据工作目录配置并初始化标准子目录。 */
export function updateToolboxSettings(
  payload: ToolboxSettingUpdateRequest,
  config?: AxiosRequestConfig,
): Promise<ToolboxSetting> {
  return http.put<ToolboxSetting>('/api/v1/admin/toolbox/settings', payload, config)
}

/** 浏览数据工作目录内的文件与子文件夹。 */
export function browseToolboxFiles(
  params: { path?: string; onlyDirs?: boolean } = {},
  config?: AxiosRequestConfig,
): Promise<ToolboxBrowse> {
  return http.get<ToolboxBrowse>('/api/v1/admin/toolbox/files', { ...config, params })
}

/** 在数据工作目录内新建文件夹。 */
export function createToolboxFolder(
  path: string,
  config?: AxiosRequestConfig,
): Promise<ToolboxFileEntry> {
  return http.post<ToolboxFileEntry>('/api/v1/admin/toolbox/files/mkdir', { path }, config)
}

/** 探测数据工作目录内栅格文件的原始坐标系信息（最多 64 项）。 */
export function inspectToolboxRasterCrs(
  paths: string[],
  config?: AxiosRequestConfig,
): Promise<ToolboxCrsInspectView> {
  return http.post<ToolboxCrsInspectView>(
    '/api/v1/admin/toolbox/files/inspect-crs',
    { paths },
    config,
  )
}

/** 分页查询工具箱任务列表。 */
export function listToolboxJobs(
  params: ToolboxJobListQuery = {},
  config?: AxiosRequestConfig,
): Promise<PageResult<ToolboxJob>> {
  return http.get<PageResult<ToolboxJob>>('/api/v1/admin/toolbox/jobs', { ...config, params })
}

/** 获取工具箱任务详情。 */
export function getToolboxJob(id: number, config?: AxiosRequestConfig): Promise<ToolboxJob> {
  return http.get<ToolboxJob>(`/api/v1/admin/toolbox/jobs/${id}`, config)
}

/** 提交工具箱处理任务。 */
export function createToolboxJob(
  payload: ToolboxJobCreateRequest,
  config?: AxiosRequestConfig,
): Promise<ToolboxJob> {
  return http.post<ToolboxJob>('/api/v1/admin/toolbox/jobs', payload, config)
}

/** 重试失败或已取消的工具箱任务。 */
export function retryToolboxJob(id: number, config?: AxiosRequestConfig): Promise<ToolboxJob> {
  return http.post<ToolboxJob>(`/api/v1/admin/toolbox/jobs/${id}/retry`, undefined, config)
}

/** 取消待执行或运行中的工具箱任务。 */
export function cancelToolboxJob(id: number, config?: AxiosRequestConfig): Promise<ToolboxJob> {
  return http.post<ToolboxJob>(`/api/v1/admin/toolbox/jobs/${id}/cancel`, undefined, config)
}
