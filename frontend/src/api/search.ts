import client from './client';
import type { SessionResponse } from '@/types';

export interface GlobalSearchProject {
  id: string;
  name: string;
  description?: string | null;
  source_type?: string | null;
  status?: string;
  updated_at?: string | null;
}

export interface GlobalSearchKnowledge {
  knowledge_id: string;
  id?: string;
  project_id: string;
  project_name?: string | null;
  knowledge_type: string;
  node_type?: string;
  topic: string;
  title?: string;
  content?: string;
  content_preview?: string;
  freshness?: string;
  updated_at?: string | null;
  score?: number | null;
  rank_score?: number | null;
  tags?: string[];
}

export interface GlobalSearchResponse {
  query: string;
  projects: GlobalSearchProject[];
  sessions: SessionResponse[];
  knowledge: GlobalSearchKnowledge[];
  counts: {
    projects: number;
    sessions: number;
    knowledge: number;
  };
  degraded?: boolean;
  degraded_reason?: string | null;
}

export async function globalSearch(params: {
  q: string;
  limit?: number;
  knowledgeTypes?: string;
}): Promise<GlobalSearchResponse> {
  const { data } = await client.get<GlobalSearchResponse>('/search', {
    params: {
      q: params.q,
      limit: params.limit ?? 20,
      ...(params.knowledgeTypes ? { knowledge_types: params.knowledgeTypes } : {}),
    },
  });
  return data;
}
