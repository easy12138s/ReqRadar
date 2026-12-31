import client from './client';

export interface ExecutionCallRecord {
  call_id: string;
  run_id: string;
  task_type: string;
  session_id: string | null;
  step_index: number | null;
  attempt_index: number;
  retry_of_call_id: string | null;
  fallback_of_call_id: string | null;
  call_snapshot_id: string | null;
  requested_model_id: string;
  actual_model_id: string | null;
  status: string;
  error_type: string | null;
  error_code: string | null;
  error_message: string | null;
  usage: Record<string, unknown>;
  cache: Record<string, unknown>;
  latency_ms: number | null;
  ttft_ms: number | null;
  ttft_source: string | null;
  currency: string | null;
  total_cost: number | null;
  cost_source: string;
  fallback_used: boolean;
  fallback_reason: string | null;
  degraded_params: Record<string, unknown>;
  snapshot_ref?: { snapshot_id: string; model_config_hash?: string } | null;
}

export interface ExecutionRunRecord {
  run_id: string;
  session_id: string | null;
  task_type: string;
  status: string;
  model: string | null;
  agent_key: string | null;
  agent_version: number | null;
  profile_version: number | null;
  call_count: number;
  retry_count: number;
  fallback_count: number;
  usage: Record<string, unknown>;
  cost_total: Record<string, unknown>;
  duration_ms: number | null;
  failure_reason: string | null;
  error_code: string | null;
  run_snapshot_id: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string | null;
  calls?: ExecutionCallRecord[];
  snapshot_ref?: { snapshot_id: string; model_config_hash?: string } | null;
}

export interface SessionExecutionTrace {
  session_id: string;
  runs: ExecutionRunRecord[];
  total: number;
}

export async function getSessionExecutionTrace(sessionId: string): Promise<SessionExecutionTrace> {
  const { data } = await client.get(`/sessions/${sessionId}/runs`);
  return data;
}
