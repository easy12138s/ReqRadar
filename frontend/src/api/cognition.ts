import client from './client';

export interface CognitionDimension {
  key: string;
  label: string;
  status: 'empty' | 'partial' | 'ready' | 'stale' | 'conflict';
  item_count: number;
  stale_count: number;
  pending_count: number;
  signals: string[];
}

export interface CognitionAttention {
  kind: string;
  count: number;
  message: string;
  action?: { route: string; label: string };
}

export interface CognitionActivity {
  kind: string;
  title: string;
  at?: string | null;
  actor?: string | null;
}

export interface CognitionSource {
  source_id: string;
  kind: string;
  revision?: string | null;
  index_status: string;
  indexed_at?: string | null;
  last_sync_at?: string | null;
}

export interface CognitionView {
  project: {
    id: string;
    name: string;
    description?: string | null;
    status: string;
    source_type?: string | null;
  };
  scan: Record<string, unknown> | null;
  profile: Record<string, unknown> | null;
  sources: CognitionSource[];
  dimensions: CognitionDimension[];
  attention: CognitionAttention[];
  recent_activity: CognitionActivity[];
  generated_at: string;
  warnings?: string[];
}

export interface PortfolioCognition {
  status: string;
  attention_count: number;
  knowledge_total: number;
  pending_reviews: number;
  index_status: string;
  profile_present: boolean;
  dimensions_ready: number;
  dimensions: CognitionDimension[];
}

export interface PortfolioItem {
  id: string;
  name: string;
  description?: string | null;
  status: string;
  source_type?: string | null;
  repo_path?: string | null;
  tech_stack?: Record<string, unknown> | string[] | null;
  index_status: string;
  indexed_at?: string | null;
  last_sync_at?: string | null;
  updated_at?: string | null;
  profile_present: boolean;
  profile_status: string;
  knowledge_total: number;
  module_count: number;
  requirement_count: number;
  pending_reviews: number;
  dimensions: CognitionDimension[];
  dimensions_ready: number;
  attention_count: number;
  attention: CognitionAttention[];
  latest_change_at?: string | null;
  cognition: PortfolioCognition;
}

export interface PortfolioResponse {
  items: PortfolioItem[];
  total: number;
  summary: {
    total: number;
    ready: number;
    attention_required: number;
    indexing: number;
    no_cognition: number;
  };
}

export async function getCognition(projectId: string): Promise<CognitionView> {
  const { data } = await client.get<CognitionView>(`/projects/${projectId}/cognition`);
  return data;
}

export interface CognitionAuditCheck {
  key: string;
  label: string;
  status: 'pass' | 'warn' | 'fail';
  detail: string;
}

export interface CognitionAuditReport {
  project_id: string;
  generated_at: string;
  ready: boolean;
  failed_checks: string[];
  warning_checks: string[];
  checks: CognitionAuditCheck[];
  code: Record<string, number>;
  knowledge: {
    total: number;
    by_type: Record<string, number>;
    by_freshness: Record<string, number>;
    by_trust: Record<string, number>;
    needs_review: number;
    sourced_or_verified_ratio: number;
    pending_reviews: number;
  };
  thresholds: Record<string, number | string>;
}

export async function getCognitionAudit(projectId: string): Promise<CognitionAuditReport> {
  const { data } = await client.get<CognitionAuditReport>(`/projects/${projectId}/cognition/audit`);
  return data;
}

export async function recomputeGovernance(projectId: string, dryRun = false): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/projects/${projectId}/governance/recompute`, null, {
    params: { dry_run: dryRun },
  });
  return data;
}

export async function getPortfolio(params?: { limit?: number; offset?: number }): Promise<PortfolioResponse> {
  const { data } = await client.get<PortfolioResponse>('/projects/portfolio', { params });
  return data;
}

export async function listCodeModules(
  projectId: string,
  params?: { path_prefix?: string; q?: string; limit?: number; offset?: number },
): Promise<{ items: CodeModuleItem[]; total: number }> {
  const { data } = await client.get(`/projects/${projectId}/code/modules`, { params });
  return data;
}

export interface CodeModuleItem {
  id: string;
  module_type: string;
  qualified_name: string;
  short_name: string;
  file_path: string;
  line_start: number;
  line_end?: number | null;
  signature?: string | null;
}

export interface ModuleCodeView {
  items: CodeModuleItem[];
  code_modules?: CodeModuleItem[];
  total: number;
  edges: { from_id: string; to_id: string; dep_type: string }[];
  prefixes?: string[];
}

export async function getModuleCode(
  projectId: string,
  nodeId: string,
  params?: { limit?: number },
): Promise<ModuleCodeView> {
  const { data } = await client.get<ModuleCodeView>(
    `/projects/${projectId}/modules/${nodeId}/code`,
    { params },
  );
  return data;
}

export interface RevisionItem {
  id?: string;
  seq?: number;
  node_id?: string;
  version: number;
  action: string;
  title?: string;
  content?: string;
  content_truncated?: boolean;
  properties?: Record<string, unknown>;
  tags?: string[];
  source?: Record<string, unknown>;
  quality?: Record<string, unknown>;
  freshness?: string;
  status?: string;
  confidence_score?: number;
  actor?: string;
  operation_id?: string | null;
  created_at?: string | null;
}

export async function listNodeRevisions(
  projectId: string,
  nodeId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ node_id: string; total: number; items: RevisionItem[] }> {
  const { data } = await client.get(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/revisions`,
    { params },
  );
  return data;
}

export async function getNodeRevision(
  projectId: string,
  nodeId: string,
  version: number,
): Promise<RevisionItem> {
  const { data } = await client.get(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/revisions/${version}`,
  );
  return data;
}

export async function restoreNodeRevision(
  projectId: string,
  nodeId: string,
  body: { version: number; operation_id?: string },
): Promise<Record<string, unknown>> {
  const { data } = await client.post(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/restore`,
    body,
  );
  return data;
}

export async function submitNodeCreate(
  projectId: string,
  body: {
    entity_type?: string;
    operation_id?: string;
    title: string;
    content?: string;
    properties: Record<string, unknown>;
    tags?: string[];
    source?: Record<string, unknown>;
  },
): Promise<{
  project_id: string;
  batch_id?: string;
  status?: string;
  decision?: string | null;
}> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/nodes`, body);
  return data;
}

export interface WatermarkItem {
  id: string;
  project_id: string;
  label: string;
  revision_seq: number;
  source_revisions: Record<string, string>;
  indexed_revision?: string | null;
  created_by?: string | null;
  created_at?: string | null;
}

export async function listWatermarks(
  projectId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ project_id: string; total: number; items: WatermarkItem[] }> {
  const { data } = await client.get(`/projects/${projectId}/cognition/watermarks`, { params });
  return data;
}

export async function createWatermark(
  projectId: string,
  body: { label: string; source_revisions?: Record<string, string>; indexed_revision?: string },
): Promise<WatermarkItem> {
  const { data } = await client.post(`/projects/${projectId}/cognition/watermarks`, body);
  return data;
}

export interface CognitionChanges {
  project_id: string;
  from: { watermark_id: string; revision_seq: number };
  to: { watermark_id: string; revision_seq: number };
  added: ChangeItem[];
  updated: ChangeItem[];
  stale: ChangeItem[];
  archived: ChangeItem[];
  superseded: ChangeItem[];
  restored: ChangeItem[];
  summary: Record<string, number>;
}

export interface ChangeItem {
  node_id: string;
  version: number;
  action: string;
  title: string;
  freshness: string;
  status: string;
  actor?: string;
  created_at?: string | null;
}

export async function getCognitionChanges(
  projectId: string,
  params: { from: string; to?: string },
): Promise<CognitionChanges> {
  const { data } = await client.get(`/projects/${projectId}/cognition/changes`, { params });
  return data;
}

export async function updateKnowledgeNode(
  projectId: string,
  nodeId: string,
  body: {
    base_version: number;
    operation_id?: string;
    title?: string;
    content?: string;
    properties?: Record<string, unknown>;
    tags?: string[];
    source?: Record<string, unknown>;
  },
): Promise<{
  project_id: string;
  node_id: string;
  batch_id?: string;
  status?: string;
  decision?: string | null;
}> {
  const { data } = await client.put(
    `/projects/${projectId}/knowledge/nodes/${nodeId}`,
    body,
  );
  return data;
}
