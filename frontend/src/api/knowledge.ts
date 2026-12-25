import client from './client';
import type {
  KnowledgeAuditItem,
  KnowledgeAuditResponse,
  KnowledgeEntry,
  KnowledgeGraphExplorerResponse,
  KnowledgeGraphResponse,
  KnowledgeOutboxItem,
  KnowledgeOutboxStats,
  KnowledgeOverview,
  KnowledgeQueryParams,
  KnowledgeReindexTask,
  KnowledgeSubgraphResponse,
  KnowledgeTreeResponse,
} from '@/types/knowledge';

export async function queryKnowledge(params: KnowledgeQueryParams): Promise<{
  items: KnowledgeEntry[];
  total: number;
  degraded?: boolean;
  degraded_reason?: string | null;
  query_terms?: string[];
  candidates_total?: number;
}> {
  const { project_id, ...body } = params;
  const { data } = await client.post(`/projects/${project_id}/knowledge`, body);
  return data;
}

export async function getProjectKnowledge(
  projectId: string,
  params?: {
    types?: string;
    limit?: number;
    offset?: number;
    freshness?: string;
  },
): Promise<{
  items: KnowledgeEntry[];
  total?: number;
  limit?: number;
  offset?: number;
  summaries?: Record<string, number>;
  freshness_summary?: Record<string, number>;
  has_more?: boolean;
}> {
  const query: Record<string, string | number> = {};
  if (params?.types) query.knowledge_types = params.types;
  if (params?.limit != null) query.limit = params.limit;
  if (params?.offset != null) query.offset = params.offset;
  if (params?.freshness) query.freshness = params.freshness;
  const { data } = await client.get(`/projects/${projectId}/knowledge`, {
    params: Object.keys(query).length > 0 ? query : undefined,
  });
  return data;
}

export async function getKnowledgeDetail(projectId: string, knowledgeId: string): Promise<KnowledgeEntry> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/${knowledgeId}`);
  return data;
}

/** 最近知识更新条目（Dashboard 卡片用） */
export interface RecentKnowledgeItem {
  id: string;
  knowledge_id?: string;
  project_id?: string;
  knowledge_type: string;
  node_type?: string;
  freshness: string;
  updated_at: string;
  topic?: string;
  payload: Record<string, unknown>;
}

/** 热门领域标签（Dashboard 标签云用） */
export interface HotTopic {
  topic: string;
  count: number;
}

/** 查询最近更新的 L3 知识（Dashboard "最近知识更新" 卡片用） */
export async function getRecentKnowledge(limit = 4): Promise<RecentKnowledgeItem[]> {
  const { data } = await client.get(`/knowledge/recent`, { params: { limit } });
  return data.items;
}

/** 查询热门知识领域（Dashboard "热门领域标签云" 用） */
export async function getHotTopics(limit = 10): Promise<HotTopic[]> {
  const { data } = await client.get(`/knowledge/topics`, { params: { limit } });
  return data.items;
}

/** AI 重建项目知识库：基于项目画像提交知识候选（knowledge-service 审批流） */
export async function rebuildProjectKnowledge(projectId: string): Promise<{
  project_id: string;
  created: number;
  considered: number;
  total: number;
  pending?: number;
  batch_id?: string;
  status?: string;
  decision?: string | null;
}> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/rebuild`);
  return data;
}

/** 废弃单条知识 */
export async function deprecateKnowledge(
  projectId: string,
  knowledgeId: string,
  knowledgeType: string,
  reason: string,
): Promise<{ id: string; knowledge_id?: string; freshness: string; status?: string }> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/${knowledgeId}/deprecate`, {
    knowledge_type: knowledgeType,
    reason,
  });
  return data;
}

/** 获取项目知识画像（knowledge-service ProjectProfile） */
export async function getKnowledgeProfile(projectId: string): Promise<{ project_id: string; profile: Record<string, unknown> | null }> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/profile`);
  return data;
}

/** 提交项目知识画像候选（审批流） */
export async function putKnowledgeProfile(
  projectId: string,
  body: Record<string, unknown>,
): Promise<{ project_id: string; batch_id?: string; status?: string; decision?: string | null }> {
  const { data } = await client.put(`/projects/${projectId}/knowledge/profile`, body);
  return data;
}

/** 项目知识可视化总览 */
export async function getKnowledgeOverview(projectId: string): Promise<KnowledgeOverview> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/overview`);
  return data;
}

/** 项目知识图谱节点页 + 内部关系边 */
export async function getKnowledgeGraph(
  projectId: string,
  params?: {
    node_types?: string[];
    status?: string;
    freshness?: string;
    q?: string;
    limit?: number;
    offset?: number;
  },
): Promise<KnowledgeGraphResponse> {
  const search = new URLSearchParams();
  if (params?.node_types?.length) search.set('node_types', params.node_types.join(','));
  if (params?.status) search.set('status', params.status);
  if (params?.freshness) search.set('freshness', params.freshness);
  if (params?.q) search.set('q', params.q);
  if (params?.limit != null) search.set('limit', String(params.limit));
  if (params?.offset != null) search.set('offset', String(params.offset));
  const query = search.toString();
  const { data } = await client.get(`/projects/${projectId}/graph${query ? `?${query}` : ''}`);
  return data;
}

/** Knowledge Graph Explorer 全量轻量图快照（节点 + 全部真实关系边） */
export async function getKnowledgeGraphExplorer(
  projectId: string,
  params?: { status?: string; limit?: number },
): Promise<KnowledgeGraphExplorerResponse> {
  const { data } = await client.get(`/projects/${projectId}/graph/explorer`, { params });
  return data;
}

/** 需求中心关系树（Requirement + 一跳关联资产） */
export async function getKnowledgeGraphTree(
  projectId: string,
  params?: { status?: string; q?: string; limit?: number; offset?: number },
): Promise<KnowledgeTreeResponse> {
  const { data } = await client.get(`/projects/${projectId}/graph/tree`, { params });
  return data;
}

/** 节点子图（详情抽屉关系/邻居展开） */
export async function getKnowledgeSubgraph(
  projectId: string,
  nodeId: string,
  params?: { depth?: number; max_nodes?: number },
): Promise<KnowledgeSubgraphResponse> {
  const { data } = await client.get(`/projects/${projectId}/graph/subgraph`, {
    params: { node_id: nodeId, depth: params?.depth ?? 1, max_nodes: params?.max_nodes ?? 60 },
  });
  return data;
}

/** 知识变更/审计日志 */
export async function getKnowledgeChangelog(
  projectId: string,
  params?: {
    scope?: 'node' | 'all';
    knowledge_id?: string;
    knowledge_type?: string;
    change_type?: string;
    actor?: string;
    limit?: number;
  },
): Promise<KnowledgeAuditResponse> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/changelog`, { params });
  return data;
}

/** 向量重建任务列表 */
export async function getKnowledgeReindexTasks(
  projectId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ items: KnowledgeReindexTask[]; limit: number; offset: number }> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/reindex`, { params });
  return data;
}

/** 创建向量重建任务（全项目或指定节点） */
export async function createKnowledgeReindex(
  projectId: string,
  body?: { node_ids?: string[]; batch_size?: number },
): Promise<{ task_id: string; project_id: string; reused?: boolean }> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/reindex`, body ?? {});
  return data;
}

/** 知识 outbox 状态统计 */
export async function getKnowledgeOutboxStats(projectId?: string): Promise<{ stats: KnowledgeOutboxStats }> {
  const { data } = await client.get(`/knowledge/outbox/stats`, {
    params: projectId ? { project_id: projectId } : undefined,
  });
  return data;
}

/** 知识 outbox 列表（管理员） */
export async function listKnowledgeOutbox(params?: {
  status?: string;
  project_id?: string;
  limit?: number;
  offset?: number;
}): Promise<{ items: KnowledgeOutboxItem[]; total: number; limit: number; offset: number }> {
  const { data } = await client.get(`/knowledge/outbox`, { params });
  return data;
}

/** 人工重投 dead_letter outbox */
export async function requeueKnowledgeOutbox(outboxId: string): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/knowledge/outbox/${outboxId}/requeue`);
  return data;
}

/** 清理过期 outbox */
export async function cleanupKnowledgeOutbox(): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/knowledge/outbox/cleanup`);
  return data;
}

/** 待审知识候选批次 */
export interface PendingKnowledgeBatch {
  batch_id: string;
  project_id: string;
  submission_id?: string | null;
  batch_type: string;
  status: string;
  operation_id?: string | null;
  submitted_by?: string;
  submitted_at?: string;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_comment?: string | null;
  title?: string | null;
  entity_types?: string[];
  item_count?: number;
  summary?: string;
  conflict?: { has_conflict: boolean; conflicting_count: number; checked_at?: string | null } | null;
  duplicates?: {
    same_title_pending?: number;
    same_title_approved?: boolean;
    exact_content_pending?: boolean;
  } | null;
  conflict_hint?: Record<string, unknown> | null;
  items?: Array<{
    id: string;
    seq: number;
    item_type: string;
    action: string;
    entity_type: string;
    payload: Record<string, unknown>;
    target_id?: string | null;
  }>;
}

export interface PendingKnowledgeQueue {
  batches: PendingKnowledgeBatch[];
  total: number;
  returned?: number;
  has_more?: boolean;
  limit?: number;
  offset?: number;
  summary: Record<string, unknown>;
}

export async function getPendingKnowledge(
  projectId: string,
  params?: { limit?: number; offset?: number; batch_type?: string },
): Promise<PendingKnowledgeQueue> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/pending`, { params });
  return data;
}

export async function getKnowledgeBatch(
  projectId: string,
  batchId: string,
): Promise<PendingKnowledgeBatch> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/batches/${batchId}`);
  return data;
}

export async function approveKnowledgeBatch(
  projectId: string,
  batchId: string,
  reviewComment?: string,
): Promise<Record<string, unknown>> {
  const { data } = await client.post(
    `/projects/${projectId}/knowledge/batches/${batchId}/approve`,
    { review_comment: reviewComment ?? null },
    { timeout: 120_000 },
  );
  return data;
}

export async function rejectKnowledgeBatch(
  projectId: string,
  batchId: string,
  reviewComment: string,
): Promise<Record<string, unknown>> {
  const { data } = await client.post(
    `/projects/${projectId}/knowledge/batches/${batchId}/reject`,
    { review_comment: reviewComment },
    { timeout: 120_000 },
  );
  return data;
}

export async function processKnowledgeBatches(
  projectId: string,
  body: {
    action: 'auto' | 'approve' | 'reject';
    batch_ids?: string[];
    submission_id?: string;
    review_comment?: string;
    limit?: number;
  },
): Promise<Record<string, unknown>> {
  // 批量审批会逐批执行冲突检测/embedding，可能超过全局 30s 超时；
  // 放宽该请求超时避免客户端中断后用户重复点击（服务端仍按批次幂等提交）。
  const { data } = await client.post(`/projects/${projectId}/knowledge/batches/process`, body, {
    timeout: 300_000,
  });
  return data;
}

export async function createKnowledgeNode(
  projectId: string,
  body: {
    entity_type: string;
    title: string;
    content?: string;
    properties?: Record<string, unknown>;
    tags?: string[];
    source?: Record<string, unknown>;
    operation_id?: string;
  },
): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/nodes`, body);
  return data;
}

export async function updateKnowledgeNode(
  projectId: string,
  nodeId: string,
  body: {
    base_version: number;
    title?: string;
    content?: string;
    properties?: Record<string, unknown>;
    tags?: string[];
    source?: Record<string, unknown>;
    operation_id?: string;
  },
): Promise<Record<string, unknown>> {
  const { data } = await client.put(`/projects/${projectId}/knowledge/nodes/${nodeId}`, body);
  return data;
}

export async function createKnowledgeEdge(
  projectId: string,
  body: {
    from_ref: string;
    to_ref: string;
    edge_type: string;
    properties?: Record<string, unknown>;
    operation_id?: string;
  },
): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/edges`, body);
  return data;
}

export async function verifyKnowledge(
  projectId: string,
  knowledgeId: string,
  note?: string,
): Promise<KnowledgeEntry & { quality?: Record<string, unknown> }> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/${knowledgeId}/verify`, {
    note: note ?? null,
  });
  return data;
}

export interface KnowledgeRevision {
  id?: string;
  seq?: number;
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

export async function listKnowledgeNodeRevisions(
  projectId: string,
  nodeId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ node_id: string; total: number; items: KnowledgeRevision[] }> {
  const { data } = await client.get(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/revisions`,
    { params },
  );
  return data;
}

export async function getKnowledgeNodeRevision(
  projectId: string,
  nodeId: string,
  version: number,
): Promise<KnowledgeRevision> {
  const { data } = await client.get(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/revisions/${version}`,
  );
  return data;
}

export async function restoreKnowledgeNodeRevision(
  projectId: string,
  nodeId: string,
  body: { version: number; operation_id?: string },
): Promise<KnowledgeEntry & { version?: number }> {
  const { data } = await client.post(
    `/projects/${projectId}/knowledge/nodes/${nodeId}/restore`,
    body,
  );
  return data;
}

export type { KnowledgeAuditItem };
