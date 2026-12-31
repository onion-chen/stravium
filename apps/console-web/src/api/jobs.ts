import { http } from '@/utils/http'
import type { PageQuery, PageResult } from '@/types/api'
import type { CreateJobRequest, GisJob, JobQueue, JobStatus } from '@/types/domain'

export interface JobListQuery extends PageQuery {
  status?: JobStatus
  queue?: JobQueue
  datasetId?: number
  jobType?: string
  keyword?: string
}

export function listJobs(params: JobListQuery = {}): Promise<PageResult<GisJob>> {
  return http.get<PageResult<GisJob>>('/api/v1/admin/jobs', { params })
}

export function getJob(id: number): Promise<GisJob> {
  return http.get<GisJob>(`/api/v1/admin/jobs/${id}`)
}

export function createJob(payload: CreateJobRequest): Promise<GisJob> {
  return http.post<GisJob>('/api/v1/admin/jobs', payload)
}

export function retryJob(id: number): Promise<GisJob> {
  return http.post<GisJob>(`/api/v1/admin/jobs/${id}/retry`)
}

export function cancelJob(id: number): Promise<GisJob> {
  return http.post<GisJob>(`/api/v1/admin/jobs/${id}/cancel`)
}
