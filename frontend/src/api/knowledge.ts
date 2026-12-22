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
