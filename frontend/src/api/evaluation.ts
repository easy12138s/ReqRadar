import client from './client';

export interface EvaluationGoldItem {
  item_id?: string;
  layer?: string;
  severity?: string;
  repo?: string;
  statement?: string;
  evidence?: Record<string, unknown> | string;
  match_keys?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface EvaluationTask {
  id: string;
  project_id: string;
  task_key: string;
  category: string;
  difficulty: string;
  split: 'dev' | 'holdout';
  status: 'draft' | 'reviewed' | 'locked';
  title: string;
  prompt: string;
  repo_scope: string[];
  snapshot_ref: Record<string, unknown>;
  source_provenance: Record<string, unknown>;
  gold_items: EvaluationGoldItem[];
  negative_examples: unknown[];
  rubric: Record<string, unknown>;
  exclusion_list: string[];
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface EvaluationTaskInput {
  task_key: string;
  category: string;
  title: string;
  prompt: string;
  difficulty?: string;
  split?: 'dev' | 'holdout';
  status?: 'draft' | 'reviewed' | 'locked';
  repo_scope?: string[];
  snapshot_ref?: Record<string, unknown>;
  source_provenance?: Record<string, unknown>;
  gold_items?: EvaluationGoldItem[];
  negative_examples?: unknown[];
  rubric?: Record<string, unknown>;
  exclusion_list?: string[];
}

export interface EvaluationRun {
  id: string;
  project_id: string;
  task_id: string;
  arm: 'A' | 'B' | 'C';
  repeat_index: number;
  status: string;
  model: string | null;
  harness_version: string | null;
  config: Record<string, unknown>;
  output: Record<string, unknown>;
  trace: Record<string, unknown>;
  tokens: number;
  duration_ms: number;
  score: Record<string, unknown>;
  created_by: string;
  created_at: string | null;
}

export interface EvaluationReport {
  project_id: string;
  total_runs: number;
  include_holdout: boolean;
  harness_version?: string | null;
  available_harness_versions?: string[];
  arms: Record<
    'A' | 'B' | 'C',
    {
      runs: number;
      tasks: number;
      metrics: Record<string, number>;
      avg_tokens: number;
      avg_duration_ms: number;
    }
  >;
}

export async function listEvaluationTasks(
  projectId: string,
  params?: { include_holdout?: boolean; category?: string; split?: string },
): Promise<{ items: EvaluationTask[]; include_holdout: boolean }> {
  const { data } = await client.get(`/projects/${projectId}/evaluation/tasks`, { params });
  return data;
}

export async function createEvaluationTask(
  projectId: string,
  req: EvaluationTaskInput,
): Promise<EvaluationTask> {
  const { data } = await client.post(`/projects/${projectId}/evaluation/tasks`, req);
  return data;
}

export async function updateEvaluationTask(
  projectId: string,
  taskId: string,
  req: EvaluationTaskInput,
): Promise<EvaluationTask> {
  const { data } = await client.put(`/projects/${projectId}/evaluation/tasks/${taskId}`, req);
  return data;
}

export async function lockEvaluationTask(projectId: string, taskId: string): Promise<EvaluationTask> {
  const { data } = await client.post(`/projects/${projectId}/evaluation/tasks/${taskId}/lock`);
  return data;
}

export async function importEvaluationPack(
  projectId: string,
  tasks: EvaluationTaskInput[],
): Promise<{ created: number; updated: number; skipped: number; errors: Array<Record<string, unknown>> }> {
  const { data } = await client.post(`/projects/${projectId}/evaluation/pack/import`, { tasks });
  return data;
}

export async function exportEvaluationPack(
  projectId: string,
  includeHoldout = false,
): Promise<{ project_id: string; tasks: EvaluationTask[] }> {
  const { data } = await client.get(`/projects/${projectId}/evaluation/pack`, {
    params: { include_holdout: includeHoldout },
  });
  return data;
}

export async function listEvaluationRuns(
  projectId: string,
  params?: { task_id?: string; arm?: string; limit?: number; offset?: number },
): Promise<{ items: EvaluationRun[] }> {
  const { data } = await client.get(`/projects/${projectId}/evaluation/runs`, { params });
  return data;
}

export async function createEvaluationRun(
  projectId: string,
  req: {
    task_id: string;
    arm: 'A' | 'B' | 'C';
    repeat_index?: number;
    status?: string;
    model?: string;
    harness_version?: string;
    config?: Record<string, unknown>;
    output?: Record<string, unknown>;
    trace?: Record<string, unknown>;
    tokens?: number;
    duration_ms?: number;
    score?: Record<string, unknown>;
  },
): Promise<EvaluationRun> {
  const { data } = await client.post(`/projects/${projectId}/evaluation/runs`, req);
  return data;
}

export async function getEvaluationReport(
  projectId: string,
  includeHoldout = false,
  harnessVersion?: string,
): Promise<EvaluationReport> {
  const { data } = await client.get(`/projects/${projectId}/evaluation/report`, {
    params: {
      include_holdout: includeHoldout,
      ...(harnessVersion ? { harness_version: harnessVersion } : {}),
    },
  });
  return data;
}
