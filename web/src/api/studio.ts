// Studio（配音工作台）API 客户端：只做类型化转发，请求头/鉴权/错误由 client.ts 统一处理。
import { apiDelete, apiGet, apiPatch, apiPost } from './client'
import type {
  OkResponse,
  StudioCacheClearResult,
  StudioDesignSamplesBody,
  StudioEmotionTagsResponse,
  StudioExport,
  StudioExportBody,
  StudioJob,
  StudioJobAccepted,
  StudioLabelBody,
  StudioLabelResult,
  StudioLine,
  StudioLinePatchBody,
  StudioLineTakesResponse,
  StudioProjectCreateBody,
  StudioProjectDetail,
  StudioProjectList,
  StudioProjectPatchBody,
  StudioRenderBody,
  StudioRenderProjectBody,
  StudioRole,
  StudioRoleCreateBody,
  StudioRolePatchBody,
  StudioSample,
  StudioSamplesResponse,
  StudioSelectSampleBody,
  StudioSplitBody,
  StudioUploadSampleBody,
} from './types'

export const studioApi = {
  listProjects(): Promise<StudioProjectList> {
    return apiGet<StudioProjectList>('/studio/projects')
  },
  createProject(body: StudioProjectCreateBody): Promise<StudioProjectDetail> {
    return apiPost<StudioProjectDetail>('/studio/projects', body)
  },
  getProject(projectId: string): Promise<StudioProjectDetail> {
    return apiGet<StudioProjectDetail>(`/studio/projects/${projectId}`)
  },
  patchProject(projectId: string, body: StudioProjectPatchBody): Promise<StudioProjectDetail> {
    return apiPatch<StudioProjectDetail>(`/studio/projects/${projectId}`, body)
  },
  deleteProject(projectId: string): Promise<OkResponse> {
    return apiDelete<OkResponse>(`/studio/projects/${projectId}`)
  },
  splitProject(projectId: string, body: StudioSplitBody): Promise<StudioProjectDetail> {
    return apiPost<StudioProjectDetail>(`/studio/projects/${projectId}/split`, body)
  },
  createRole(projectId: string, body: StudioRoleCreateBody): Promise<StudioRole> {
    return apiPost<StudioRole>(`/studio/projects/${projectId}/roles`, body)
  },
  patchRole(roleId: string, body: StudioRolePatchBody): Promise<StudioRole> {
    return apiPatch<StudioRole>(`/studio/roles/${roleId}`, body)
  },
  deleteRole(roleId: string): Promise<OkResponse> {
    return apiDelete<OkResponse>(`/studio/roles/${roleId}`)
  },
  patchLine(lineId: string, body: StudioLinePatchBody): Promise<StudioLine> {
    return apiPatch<StudioLine>(`/studio/lines/${lineId}`, body)
  },
  renderLine(lineId: string, body: StudioRenderBody): Promise<StudioLine> {
    return apiPost<StudioLine>(`/studio/lines/${lineId}/render`, body)
  },
  listTakes(lineId: string): Promise<StudioLineTakesResponse> {
    return apiGet<StudioLineTakesResponse>(`/studio/lines/${lineId}/takes`)
  },
  selectTake(lineId: string, takeId: string): Promise<StudioLine> {
    return apiPost<StudioLine>(`/studio/lines/${lineId}/takes/${takeId}/select`)
  },
  deleteTake(lineId: string, takeId: string): Promise<StudioLine> {
    return apiDelete<StudioLine>(`/studio/lines/${lineId}/takes/${takeId}`)
  },
  renderProject(projectId: string, body: StudioRenderProjectBody): Promise<StudioJobAccepted> {
    return apiPost<StudioJobAccepted>(`/studio/projects/${projectId}/render`, body)
  },
  getJob(jobId: string): Promise<StudioJob> {
    return apiGet<StudioJob>(`/studio/jobs/${jobId}`)
  },
  cancelJob(jobId: string): Promise<StudioJob> {
    return apiDelete<StudioJob>(`/studio/jobs/${jobId}`)
  },
  labelProject(projectId: string, body: StudioLabelBody = {}): Promise<StudioLabelResult> {
    return apiPost<StudioLabelResult>(`/studio/projects/${projectId}/label`, body)
  },
  designRoleSamples(
    roleId: string,
    body: StudioDesignSamplesBody = {},
  ): Promise<StudioSamplesResponse> {
    return apiPost<StudioSamplesResponse>(`/studio/roles/${roleId}/design-samples`, body)
  },
  uploadRoleSample(roleId: string, body: StudioUploadSampleBody): Promise<StudioSample> {
    return apiPost<StudioSample>(`/studio/roles/${roleId}/upload-sample`, body)
  },
  selectRoleSample(roleId: string, body: StudioSelectSampleBody): Promise<StudioRole> {
    return apiPost<StudioRole>(`/studio/roles/${roleId}/select-sample`, body)
  },
  clearCache(): Promise<StudioCacheClearResult> {
    return apiDelete<StudioCacheClearResult>('/studio/cache')
  },
  exportProject(projectId: string, body: StudioExportBody): Promise<StudioExport> {
    return apiPost<StudioExport>(`/studio/projects/${projectId}/export`, body)
  },
  emotionTags(): Promise<StudioEmotionTagsResponse> {
    return apiGet<StudioEmotionTagsResponse>('/studio/emotion-tags')
  },
}
