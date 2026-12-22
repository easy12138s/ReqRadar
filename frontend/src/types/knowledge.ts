export type KnowledgeType =
  | 'ProjectProfile'
  | 'Requirement'
  | 'ModuleProfile'
  | 'Constraint'
  | 'Glossary'
  | 'Risk'
  | 'Incident'
  | 'Decision'
  | 'CodeSnippet'
  | 'Solution'
  | 'DesignIntent'
  | 'Pitfall';

export type FreshnessStatus =
  | 'active'
  | 'stale'
  | 'conflicted'
  | 'deprecated'
  | 'superseded';

export interface KnowledgeEntry {
  knowledge_id: string;
  project_id: string;
  knowledge_type: KnowledgeType;
  node_type?: string;
  legacy_knowledge_type?: string;
  topic: string;
  content: string;
  confidence: number;
  freshness: FreshnessStatus;
  evidence_ids: string[];
  created_at: string;
  updated_at: string;
  status?: string;
  version?: number;
  tags?: string[];
  properties?: Record<string, unknown>;
  score?: number | null;
  rank_score?: number | null;
  rank_score_kind?: string | null;
  score_kind?: string | null;
  vector_ready?: boolean;
}

export interface KnowledgeQueryParams {
  project_id: string;
  knowledge_types?: string;
  query?: string;
  top_k?: number;
}
