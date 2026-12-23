import client from './client';
import type { KnowledgeEntry, KnowledgeQueryParams } from '@/types';

export async function queryKnowledge(params: KnowledgeQueryParams): Promise<{ items: KnowledgeEntry[] }> {
  const { project_id, ...body } = params;
  const { data } = await client.post(`/projects/${project_id}/knowledge`, body);
  return data;
}

export async function getProjectKnowledge(projectId: string, types?: string): Promise<{ items: KnowledgeEntry[] }> {
  const { data } = await client.get(`/projects/${projectId}/knowledge`, {
    params: types ? { knowledge_types: types } : undefined,
  });
  return data;
}

/** 最近知识更新条目（Dashboard 卡片用） */
export interface RecentKnowledgeItem {
  id: string;
  knowledge_type: string;
  freshness: string;
  updated_at: string;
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

/** 待审知识候选批次 */
export interface PendingKnowledgeBatch {
  batch_id: string;
  project_id: string;
  submission_id?: string | null;
  batch_type: string;
  status: string;
  submitted_by?: string;
  submitted_at?: string;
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
