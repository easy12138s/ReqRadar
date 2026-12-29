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

export type ProvenanceType = 'code_fact' | 'document_fact' | 'human_confirmed' | 'ai_inferred';
export type TrustLevel = 'verified' | 'sourced' | 'candidate' | 'needs_review';
export type ImpactLevel = 'normal' | 'important' | 'critical';

export interface KnowledgeEntry {
  knowledge_id: string;
  /** 兼容旧后端 / 旧组件使用的别名 */
  id?: string;
  project_id: string;
  knowledge_type: KnowledgeType;
  node_type?: string;
  legacy_knowledge_type?: string;
  topic: string;
  title?: string;
  content: string;
  content_preview?: string;
  confidence: number;
  confidence_score?: number;
  freshness: FreshnessStatus;
  provenance_type?: ProvenanceType | null;
  trust_level?: TrustLevel | null;
  impact_level?: ImpactLevel | null;
  status?: string;
  evidence_ids: string[];
  source?: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  version?: number;
  requirement_key?: string | null;
  tags?: string[];
  properties?: Record<string, unknown>;
  quality?: Record<string, unknown>;
  score?: number | null;
  rank_score?: number | null;
  rank_score_kind?: string | null;
  score_kind?: string | null;
  vector_score?: number | null;
  vector_ready?: boolean;
  is_deleted?: boolean;
  code_binding?: AssetCodeBinding | null;
  code_stale?: boolean;
}

export interface AssetCodeModuleRef {
  code_module_id?: string | null;
  module_type?: string;
  qualified_name?: string;
  short_name?: string;
  file_path?: string;
  line_start?: number;
  line_end?: number | null;
}

export interface AssetCodeBinding {
  status: string;
  stale: boolean;
  reason?: string;
  code_ref?: Record<string, unknown>;
  code_module?: AssetCodeModuleRef | null;
  git_commit?: string | null;
}

export interface AssetCodeSummaryItem {
  node_id: string;
  title?: string | null;
  code_ref?: Record<string, unknown> | null;
  code_binding?: AssetCodeBinding | null;
  stale: boolean;
  code_module?: AssetCodeModuleRef | null;
  requirements: Array<{
    node_id?: string | null;
    requirement_key?: string | null;
    title?: string | null;
    status: string;
    source_kind?: string;
    link_type?: string;
  }>;
  recent_commits: Array<{
    commit_hash: string;
    committed_at?: string | null;
    author?: string;
    summary?: string;
  }>;
}

export interface KnowledgeQueryParams {
  project_id: string;
  query: string;
  knowledge_types?: string[];
  freshness?: string;
  min_confidence?: number;
  top_k?: number;
}

export interface KnowledgeOverview {
  project_id: string;
  nodes: {
    total: number;
    approved: number;
    archived: number;
    by_type: Record<string, number>;
    by_freshness: Record<string, number>;
    by_module: Record<string, number>;
  };
  edges: {
    total: number;
    by_type: Record<string, number>;
  };
  embeddings: {
    ready: number;
    missing: number;
    total: number;
    ready_ratio: number;
  };
  quality: {
    total_nodes: number;
    total_edges: number;
    orphan_nodes: number;
    orphan_node_ids: string[];
    duplicate_groups_count: number;
    duplicate_node_count: number;
    duplicate_groups: Array<{
      type: string;
      title: string;
      node_ids: string[];
      count: number;
    }>;
    connected_components: number;
  };
  pending: {
    batches: number;
    by_batch_type: Record<string, number>;
  };
  health: {
    database: boolean;
    embedding: {
      ok: boolean | null;
      model?: string | null;
      dimension?: number | null;
      has_rerank?: boolean | null;
      profile?: string | null;
      error?: string | null;
    };
  };
  recent_changes: KnowledgeAuditItem[];
}

export interface KnowledgeGraphEdge {
  source: string;
  target: string;
  edge_type: string;
  properties?: Record<string, unknown>;
}

export interface KnowledgeGraphResponse {
  project_id: string;
  nodes: KnowledgeEntry[];
  edges: KnowledgeGraphEdge[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  node_count: number;
  edge_count: number;
}

export interface KnowledgeGraphExplorerResponse {
  project_id: string;
  nodes: KnowledgeEntry[];
  edges: KnowledgeGraphEdge[];
  total: number;
  returned: number;
  limit: number;
  max_nodes: number;
  truncated: boolean;
  node_count: number;
  edge_count: number;
}

export interface KnowledgeTreeResponse {
  project_id: string;
  requirements: KnowledgeEntry[];
  assets: KnowledgeEntry[];
  links: KnowledgeGraphEdge[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface KnowledgeSubgraphResponse {
  project_id: string;
  node_id: string;
  nodes: KnowledgeEntry[];
  edges: KnowledgeGraphEdge[];
  truncated?: boolean;
  total_nodes?: number;
  total_edges?: number;
}

export interface KnowledgeAuditItem {
  id: string;
  knowledge_id?: string | null;
  target_type?: string | null;
  target_id?: string | null;
  knowledge_type?: string;
  node_type?: string;
  change_type?: string;
  action: string;
  actor?: string | null;
  operation_id?: string | null;
  created_at?: string | null;
  timestamp?: string | null;
  reason?: string | null;
  detail?: Record<string, unknown>;
}

export interface KnowledgeAuditResponse {
  project_id: string;
  items: KnowledgeAuditItem[];
  total: number;
  limit: number;
}

export interface KnowledgeReindexTask {
  task_id: string;
  project_id: string | null;
  status: 'pending' | 'running' | 'done' | 'failed' | string;
  total: number;
  processed: number;
  reindexed: number;
  error: string | null;
  target_node_ids: string[];
  created_by: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface KnowledgeOutboxItem {
  id: string;
  project_id: string;
  session_id: string | null;
  operation_id: string;
  status: 'pending' | 'processing' | 'delivered' | 'dead_letter' | string;
  retry_count: number;
  max_retries: number;
  last_error: string | null;
  next_retry_at: string | null;
  expires_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface KnowledgeOutboxStats {
  delivered: number;
  pending: number;
  processing: number;
  dead_letter: number;
  dead_letter_alert: number;
}
