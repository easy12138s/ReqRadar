import client from './client';

export interface ProjectResponse {
  id: string;
  name: string;
  description: string | null;
  source_type: string | null;
  status: string;
  repo_path: string | null;
  owner_id: string | null;
  profile_data: Record<string, unknown> | null;
  indexed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectListResponse {
  items: ProjectResponse[];
  total: number;
  stats?: Record<string, ProjectStats>;
}

export interface CreateProjectRequest {
  name: string;
  description?: string;
  source_type?: string;
  source_config?: Record<string, unknown>;
}

export async function listProjects(params?: { limit?: number; offset?: number; status?: string }): Promise<ProjectListResponse> {
  const { data } = await client.get<ProjectListResponse>('/projects', { params });
  return data;
}

export async function getProject(projectId: string): Promise<ProjectResponse> {
  const { data } = await client.get<ProjectResponse>(`/projects/${projectId}`);
  return data;
}

/** 项目统计信息：会话数 / 知识数 / 发布数 */
export interface ProjectStats {
  session_count: number;
  knowledge_count: number;
  release_count: number;
}

export async function getProjectStats(projectId: string): Promise<ProjectStats> {
  const { data } = await client.get<ProjectStats>(`/projects/${projectId}/stats`);
  return data;
}

export async function createProject(req: CreateProjectRequest): Promise<ProjectResponse> {
  const { data } = await client.post<ProjectResponse>('/projects', req);
  return data;
}

export async function updateProject(projectId: string, req: Partial<CreateProjectRequest>): Promise<ProjectResponse> {
  const { data } = await client.put<ProjectResponse>(`/projects/${projectId}`, req);
  return data;
}

export async function deleteProject(projectId: string): Promise<void> {
  await client.delete(`/projects/${projectId}`);
}

export interface ProjectProfileHealth {
  total: number;
  active: number;
  historical: number;
  stale: number;
  conflicted: number;
  score: number;
}

export interface ProjectProfileResponse {
  project_id: string;
  scan: Record<string, unknown> | null;
  /** deprecated: 与 scan 相同，保留兼容旧调用 */
  profile_data: Record<string, unknown> | null;
  knowledge_profile?: Record<string, unknown> | null;
  derived?: {
    health?: ProjectProfileHealth | null;
    module_knowledge_counts?: Record<string, number>;
  };
  scan_meta?: Record<string, unknown> | null;
  warnings?: string[];
}

export interface ScanProjectProfileResponse {
  project_id: string;
  scan: Record<string, unknown>;
  scan_meta?: Record<string, unknown> | null;
  warnings?: string[];
}

export async function getProjectProfile(projectId: string): Promise<ProjectProfileResponse> {
  const { data } = await client.get(`/projects/${projectId}/profile`);
  return data;
}

/** 扫描项目仓库生成画像基础数据（profile_data v2 契约） */
export async function scanProjectProfile(projectId: string): Promise<ScanProjectProfileResponse> {
  const { data } = await client.post(`/projects/${projectId}/profile/scan`);
  return data;
}

/** @deprecated 使用 scanProjectProfile；后端保留为兼容别名 */
export async function rebuildProjectProfile(projectId: string): Promise<{
  project_id: string;
  scan?: Record<string, unknown>;
  profile_data: Record<string, unknown>;
  scan_meta?: Record<string, unknown> | null;
  warnings?: string[];
}> {
  const { data } = await client.post(`/projects/${projectId}/profile/rebuild`);
  return data;
}

/** 上传压缩包创建项目（multipart/form-data） */
export async function createProjectUpload(name: string, description: string, file: File): Promise<ProjectResponse> {
  const formData = new FormData();
  formData.append('name', name);
  formData.append('description', description);
  formData.append('file', file);
  const { data } = await client.post<ProjectResponse>('/projects/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return data;
}

/** 上传需求文档到项目 */
export async function ingestDocument(projectId: string, file: File): Promise<Record<string, unknown>> {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await client.post(`/projects/${projectId}/ingest`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return data;
}

export interface ProjectSource {
  id: string;
  project_id: string;
  source_key: string;
  source_type: 'git' | 'local' | 'upload';
  location: string | null;
  branch: string | null;
  pinned_commit: string | null;
  include_patterns: string[];
  exclude_patterns: string[];
  index_git: boolean;
  is_active: boolean;
  last_indexed_commit: string | null;
  last_indexed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ProjectSourceCreateRequest {
  source_key: string;
  source_type: 'git' | 'upload';
  location: string;
  branch?: string | null;
  pinned_commit?: string | null;
  include_patterns?: string[];
  exclude_patterns?: string[];
  index_git?: boolean;
  is_active?: boolean;
}

export interface CognitionBuildTaskStep {
  step_key: string;
  step_order: number;
  status: string;
  attempts: number;
  total: number;
  processed: number;
  stats: Record<string, unknown>;
  warnings: string[];
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface CognitionBuildTask {
  task_id: string;
  project_id: string;
  task_type?: string;
  trigger?: string;
  idempotency_key?: string | null;
  status: string;
  current_step: string | null;
  options: Record<string, unknown>;
  stats: Record<string, unknown>;
  warnings: string[];
  error: string | null;
  actor: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string | null;
  steps: CognitionBuildTaskStep[];
}

export async function listProjectSources(projectId: string): Promise<{ items: ProjectSource[] }> {
  const { data } = await client.get(`/projects/${projectId}/sources`);
  return data;
}

export async function createProjectSource(projectId: string, req: ProjectSourceCreateRequest): Promise<ProjectSource> {
  const { data } = await client.post(`/projects/${projectId}/sources`, req);
  return data;
}

export async function updateProjectSource(
  projectId: string,
  sourceId: string,
  req: Partial<ProjectSourceCreateRequest>,
): Promise<ProjectSource> {
  const { data } = await client.put(`/projects/${projectId}/sources/${sourceId}`, req);
  return data;
}

export async function deleteProjectSource(projectId: string, sourceId: string): Promise<void> {
  await client.delete(`/projects/${projectId}/sources/${sourceId}`);
}

export async function createCognitionBuildTask(
  projectId: string,
  req: { options?: Record<string, unknown>; idempotency_key?: string; trigger?: string } = {},
): Promise<CognitionBuildTask> {
  const { data } = await client.post(`/projects/${projectId}/cognition-build/tasks`, req);
  return data;
}

export async function listCognitionBuildTasks(
  projectId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ items: CognitionBuildTask[]; limit: number; offset: number }> {
  const { data } = await client.get(`/projects/${projectId}/cognition-build/tasks`, { params });
  return data;
}

export async function getCognitionBuildTask(projectId: string, taskId: string): Promise<CognitionBuildTask> {
  const { data } = await client.get(`/projects/${projectId}/cognition-build/tasks/${taskId}`);
  return data;
}

export async function cancelCognitionBuildTask(projectId: string, taskId: string): Promise<CognitionBuildTask> {
  const { data } = await client.post(`/projects/${projectId}/cognition-build/tasks/${taskId}/cancel`);
  return data;
}

export interface RequirementArchivePreviewItem {
  relative_path: string;
  collection: string;
  release_code: string;
  title: string;
  content_hash: string;
  size_bytes: number;
  preview: string;
  existing_version: number;
  next_version: number;
  unchanged: boolean;
}

export interface RequirementArchivePreview {
  project_id: string;
  documents: RequirementArchivePreviewItem[];
  summary: { total: number; new: number; updated: number; unchanged: number };
}

export interface RequirementArchiveImportResult {
  project_id: string;
  items: Array<Record<string, unknown>>;
  summary: { total: number; created: number; unchanged: number; published: number };
}

export async function previewRequirementArchive(projectId: string, file: File): Promise<RequirementArchivePreview> {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await client.post(`/projects/${projectId}/requirements/import/preview`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120_000,
  });
  return data;
}

export async function importRequirementArchive(
  projectId: string,
  file: File,
  publish = true,
): Promise<RequirementArchiveImportResult> {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('publish', publish ? 'true' : 'false');
  const { data } = await client.post(`/projects/${projectId}/requirements/import`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 600_000,
  });
  return data;
}

export interface RequirementDocumentSummary {
  id: number;
  project_id: string;
  title: string;
  content: string;
  release_code: string | null;
  status: string;
  version: number;
  source_files: Array<Record<string, unknown>>;
  latest_release_id: number | null;
  latest_version: number;
  latest_release_status: string | null;
  latest_sync_status?: 'syncing' | 'synced' | 'failed' | 'unknown' | string;
  latest_published_at: string | null;
  updated_at: string | null;
}

export interface RequirementDocumentDetail extends RequirementDocumentSummary {
  releases: Array<RequirementReleaseRecord>;
  latest_release: RequirementReleaseRecord | null;
}

export interface RequirementReleaseRecord {
  id: number;
  project_id: string;
  release_code: string;
  version: number;
  title: string;
  content: string;
  status: string;
  sync_status?: 'syncing' | 'synced' | 'failed' | 'unknown' | string;
  context_json: Record<string, unknown>;
  published_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface RequirementReleaseChunk {
  position: number;
  chunk_type: string;
  section_path: string | null;
  content: string;
  content_hash: string;
  offset_start: number;
  offset_end: number;
  chunker_version: string;
}

export interface RequirementReleaseChunksResult {
  project_id: string;
  requirement_document_id: number;
  release_id: number;
  release_code: string;
  version: number;
  chunker_version: string;
  chunk_count: number;
  chunks: RequirementReleaseChunk[];
}

export interface RequirementAssetPreview {
  asset_id: string;
  filename?: string;
  mime?: string;
  size_bytes?: number;
  extraction_status?: string;
}

export interface RequirementParsePreview {
  project_id: string;
  role: 'requirement' | 'attachment';
  requirement_document_id?: number;
  document?: RequirementDocumentSummary;
  raw_context_id?: string;
  content_hash?: string;
  document_id?: string;
  source_id?: string;
  filename?: string;
  title: string;
  markdown_preview: string;
  markdown_text?: string;
  chunk_count?: number;
  section_count?: number;
  embedding_ids?: string[];
  assets: RequirementAssetPreview[];
  warnings: string[];
  converted_uri?: string;
  converter?: string;
  converter_version?: string;
}

export async function parseRequirementDocument(
  projectId: string,
  file: File,
  options: {
    role?: 'requirement' | 'attachment';
    requirementDocumentId?: number;
    title?: string;
    releaseCode?: string;
  } = {},
): Promise<RequirementParsePreview> {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('role', options.role ?? 'requirement');
  if (options.requirementDocumentId != null) formData.append('requirement_document_id', String(options.requirementDocumentId));
  if (options.title) formData.append('title', options.title);
  if (options.releaseCode) formData.append('release_code', options.releaseCode);
  const { data } = await client.post(`/projects/${projectId}/requirements/documents/parse`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 180_000,
  });
  return data;
}

export async function createRequirementTextDraft(
  projectId: string,
  req: { title: string; content: string; requirement_document_id?: number; release_code?: string },
): Promise<{ requirement_document_id: number; document: RequirementDocumentSummary; markdown_text: string; title: string }> {
  const { data } = await client.post(`/projects/${projectId}/requirements/documents`, req);
  return data;
}

export async function listProjectRequirements(projectId: string): Promise<{ items: RequirementDocumentSummary[]; total: number }> {
  const { data } = await client.get(`/projects/${projectId}/requirements`, { params: { limit: 200 } });
  return data;
}

export async function getProjectRequirement(projectId: string, documentId: number): Promise<RequirementDocumentDetail> {
  const { data } = await client.get(`/projects/${projectId}/requirements/${documentId}`);
  return data;
}

export interface RequirementPublishRequest {
  requirement_document_id: number;
  base_release_id?: number | null;
  title?: string | null;
  content?: string | null;
  priority?: string | null;
  module?: string | null;
  acceptance_criteria?: string | null;
  source_doc?: string | null;
  release_code?: string | null;
}

export interface RequirementPublishResult extends RequirementReleaseRecord {
  knowledge_sync_operation_id: string;
  requirement_key: string;
  base_release_id: number | null;
}

export async function publishRequirement(projectId: string, req: RequirementPublishRequest): Promise<RequirementPublishResult> {
  const { data } = await client.post(`/projects/${projectId}/requirements/publish`, req, { timeout: 120_000 });
  return data;
}

export async function getRequirementReleaseChunks(
  projectId: string,
  documentId: number,
  releaseId: number,
): Promise<RequirementReleaseChunksResult> {
  const { data } = await client.get(`/projects/${projectId}/requirements/${documentId}/releases/${releaseId}/chunks`);
  return data;
}
