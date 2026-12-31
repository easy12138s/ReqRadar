import client from './client';

export interface LlmProviderRecord {
  id: string;
  key: string;
  name: string;
  protocol: string;
  base_url: string;
  api_key_configured: boolean;
  api_key_masked: string;
  last4?: string | null;
  headers_configured: boolean;
  proxy_configured: boolean;
  delete_state: 'active' | 'disabled' | 'soft_deleted' | 'purged' | string;
  enabled: boolean;
  model_count?: number;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface LlmModelRecord {
  id: string;
  key: string;
  provider_id: string;
  name: string;
  model_id: string;
  capabilities: Record<string, unknown>;
  default_params: Record<string, unknown>;
  delete_state: string;
  enabled: boolean;
  pricing_snapshots?: LlmPricingSnapshotRecord[];
  created_at?: string | null;
  updated_at?: string | null;
}

export interface LlmPricingSnapshotRecord {
  id: string;
  model_id: string;
  currency: string;
  input_price_per_1k: number | null;
  output_price_per_1k: number | null;
  cached_input_price_per_1k: number | null;
  reasoning_price_per_1k: number | null;
  is_free: boolean;
  effective_from: string;
  effective_to: string | null;
  created_at?: string | null;
}

export interface LlmTestResultRecord {
  ok: boolean;
  message: string;
  latency_ms?: number;
  run_id?: string;
  call_ids?: string[];
  error_type?: string;
  error_code?: string;
  content_preview?: string;
}

export async function listLlmProviders(params?: { include_deleted?: boolean; q?: string }): Promise<{ items: LlmProviderRecord[]; total: number }> {
  const { data } = await client.get('/llm/providers', { params });
  return data;
}

export async function createLlmProvider(payload: Record<string, unknown>): Promise<LlmProviderRecord> {
  const { data } = await client.post('/llm/providers', payload);
  return data;
}

export async function updateLlmProvider(id: string, payload: Record<string, unknown>): Promise<LlmProviderRecord> {
  const { data } = await client.put(`/llm/providers/${id}`, payload);
  return data;
}

export async function updateLlmProviderCredentials(id: string, payload: { api_key?: string; headers?: Record<string, string>; proxy?: string }): Promise<LlmProviderRecord> {
  const { data } = await client.put(`/llm/providers/${id}/credentials`, payload);
  return data;
}

export async function enableLlmProvider(id: string): Promise<LlmProviderRecord> {
  const { data } = await client.post(`/llm/providers/${id}/enable`);
  return data;
}

export async function disableLlmProvider(id: string): Promise<LlmProviderRecord> {
  const { data } = await client.post(`/llm/providers/${id}/disable`);
  return data;
}

export async function deleteLlmProvider(id: string, purge = false): Promise<LlmProviderRecord & { purged?: boolean }> {
  const { data } = await client.delete(`/llm/providers/${id}`, { params: { purge } });
  return data;
}

export async function testLlmProvider(id: string, payload?: { model?: string; test_type?: string }): Promise<LlmTestResultRecord> {
  const { data } = await client.post(`/llm/providers/${id}/test`, payload ?? {});
  return data;
}

export async function listLlmModels(params?: { provider_id?: string; include_deleted?: boolean; q?: string }): Promise<{ items: LlmModelRecord[]; total: number }> {
  const { data } = await client.get('/llm/models', { params });
  return data;
}

export async function getLlmModel(id: string): Promise<LlmModelRecord> {
  const { data } = await client.get(`/llm/models/${id}`);
  return data;
}

export async function createLlmModel(payload: Record<string, unknown>): Promise<LlmModelRecord> {
  const { data } = await client.post('/llm/models', payload);
  return data;
}

export async function updateLlmModel(id: string, payload: Record<string, unknown>): Promise<LlmModelRecord> {
  const { data } = await client.put(`/llm/models/${id}`, payload);
  return data;
}

export async function enableLlmModel(id: string): Promise<LlmModelRecord> {
  const { data } = await client.post(`/llm/models/${id}/enable`);
  return data;
}

export async function disableLlmModel(id: string): Promise<LlmModelRecord> {
  const { data } = await client.post(`/llm/models/${id}/disable`);
  return data;
}

export async function deleteLlmModel(id: string, purge = false): Promise<LlmModelRecord & { purged?: boolean }> {
  const { data } = await client.delete(`/llm/models/${id}`, { params: { purge } });
  return data;
}

export async function testLlmModelCapability(id: string): Promise<LlmTestResultRecord> {
  const { data } = await client.post(`/llm/models/${id}/capability-test`, {});
  return data;
}

export async function listLlmPricing(modelId: string): Promise<{ items: LlmPricingSnapshotRecord[]; total: number }> {
  const { data } = await client.get(`/llm/models/${modelId}/pricing`);
  return data;
}

export async function createLlmPricing(modelId: string, payload: Record<string, unknown>): Promise<LlmPricingSnapshotRecord> {
  const { data } = await client.post(`/llm/models/${modelId}/pricing`, payload);
  return data;
}

export async function rotateLlmCredentials(dryRun = false): Promise<{ rotated_providers: number; dry_run: boolean }> {
  const { data } = await client.post('/llm/credentials/rotate', { dry_run: dryRun });
  return data;
}

export interface LlmToolMetadata {
  name: string;
  description: string;
  parameters_schema: Record<string, unknown>;
  required_permissions: string[];
}

export interface LlmProfileRecord {
  id: string;
  key: string;
  name: string;
  description: string | null;
  primary_model_id: string | null;
  fallback_model_id: string | null;
  params: Record<string, unknown>;
  budget: Record<string, unknown>;
  timeout_ms: number | null;
  retry_policy: Record<string, unknown>;
  version: number;
  enabled: boolean;
  deleted_at?: string | null;
}

export interface LlmAgentRecord {
  id: string;
  key: string;
  name: string;
  role: string | null;
  model_role?: string | null;
  system_prompt: string;
  profile_id: string | null;
  context_config: Record<string, unknown>;
  tools: string[];
  tools_mode: string;
  run_params: Record<string, unknown>;
  output_constraints: Record<string, unknown>;
  allowed_override_fields: string[];
  version: number;
  enabled: boolean;
  deleted_at?: string | null;
}

export interface LlmConfigVersionRecord {
  id: string;
  target_type: string;
  target_id: string;
  target_key: string | null;
  version: number;
  full_snapshot_json: Record<string, unknown>;
  diff_json: Record<string, unknown>;
  change_summary: string | null;
  created_by: string | null;
  created_at: string | null;
}

export interface LlmAgentPreview {
  mode?: 'config' | 'assembled';
  effective_params?: Record<string, unknown>;
  tools?: string[];
  config_resolution_trace?: Record<string, unknown>;
  model_role?: string | null;
  task_role?: string | null;
  system?: string;
  messages?: Array<{ role: string; content: string }>;
  prompt_hash?: string;
  assembler_version?: string;
  token_estimate?: number;
  effective_tools?: string[];
  effective_budget?: Record<string, number>;
  template?: { template_key: string; template_version: string };
  redacted?: boolean;
  side_effects?: boolean;
  source?: string;
}

export async function listLlmTools(): Promise<{ items: LlmToolMetadata[]; total: number }> {
  const { data } = await client.get('/llm/tools');
  return data;
}

export async function listLlmProfiles(params?: { q?: string; enabled?: boolean; include_deleted?: boolean; limit?: number; offset?: number }): Promise<{ items: LlmProfileRecord[]; total: number; limit: number; offset: number }> {
  const { data } = await client.get('/llm/profiles', { params });
  return data;
}

export async function createLlmProfile(payload: Record<string, unknown>): Promise<LlmProfileRecord> {
  const { data } = await client.post('/llm/profiles', payload);
  return data;
}

export async function updateLlmProfile(id: string, payload: Record<string, unknown>): Promise<LlmProfileRecord> {
  const { data } = await client.put(`/llm/profiles/${id}`, payload);
  return data;
}

export async function deleteLlmProfile(id: string): Promise<LlmProfileRecord> {
  const { data } = await client.delete(`/llm/profiles/${id}`);
  return data;
}

export async function listLlmProfileVersions(id: string): Promise<{ items: LlmConfigVersionRecord[]; total: number }> {
  const { data } = await client.get(`/llm/profiles/${id}/versions`);
  return data;
}

export async function rollbackLlmProfile(id: string, version: number): Promise<LlmProfileRecord> {
  const { data } = await client.post(`/llm/profiles/${id}/rollback`, { version });
  return data;
}

export async function listLlmAgents(params?: { q?: string; enabled?: boolean; include_deleted?: boolean; limit?: number; offset?: number }): Promise<{ items: LlmAgentRecord[]; total: number; limit: number; offset: number }> {
  const { data } = await client.get('/llm/agents', { params });
  return data;
}

export async function createLlmAgent(payload: Record<string, unknown>): Promise<LlmAgentRecord> {
  const { data } = await client.post('/llm/agents', payload);
  return data;
}

export async function updateLlmAgent(id: string, payload: Record<string, unknown>): Promise<LlmAgentRecord> {
  const { data } = await client.put(`/llm/agents/${id}`, payload);
  return data;
}

export async function deleteLlmAgent(id: string): Promise<LlmAgentRecord> {
  const { data } = await client.delete(`/llm/agents/${id}`);
  return data;
}

export async function listLlmAgentVersions(id: string): Promise<{ items: LlmConfigVersionRecord[]; total: number }> {
  const { data } = await client.get(`/llm/agents/${id}/versions`);
  return data;
}

export async function rollbackLlmAgent(id: string, version: number): Promise<LlmAgentRecord> {
  const { data } = await client.post(`/llm/agents/${id}/rollback`, { version });
  return data;
}

export async function previewLlmAgent(
  id: string,
  params?: { mode?: 'config' | 'assembled'; source?: 'sample' | 'session' | 'paste'; session_id?: string; pasted_text?: string; run_type?: string },
): Promise<LlmAgentPreview> {
  const { data } = await client.get(`/llm/agents/${id}/preview`, { params });
  return data;
}

export interface LlmObservabilityFilters {
  agent_key?: string;
  model?: string;
  project_id?: string;
  task_type?: string;
  status?: string;
  start_time?: string;
  end_time?: string;
}

export interface LlmCallRecord {
  call_id: string;
  run_id: string;
  task_type: string;
  session_id: string | null;
  step_index: number | null;
  attempt_index: number;
  retry_of_call_id: string | null;
  fallback_of_call_id: string | null;
  call_snapshot_id: string | null;
  agent_key: string | null;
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
  created_at: string | null;
  snapshot_ref?: { snapshot_id: string; model_config_hash?: string } | null;
}

export interface LlmRunSummary {
  run_id: string;
  session_id: string | null;
  task_type: string;
  project_id: string | null;
  agent_key: string | null;
  agent_version: number | null;
  profile_version: number | null;
  status: string;
  model: string | null;
  failure_reason: string | null;
  error_code: string | null;
  call_count: number;
  retry_count: number;
  fallback_count: number;
  usage: Record<string, unknown>;
  cost_total: Record<string, unknown>;
  duration_ms: number | null;
  run_snapshot_id: string | null;
  created_at: string | null;
}

export interface LlmCostSummary {
  call_count: number;
  retry_count: number;
  fallback_count: number;
  unpriced_call_count: number;
  usage: Record<string, unknown>;
  cost_total: Record<string, unknown>;
  buckets: Record<string, { estimated: number; provider_reported: number }>;
  by_currency: Array<{ currency: string; estimated: number; provider_reported: number }>;
  by_project: Array<{ project_id: string | null; call_count: number; usage: Record<string, unknown>; cost_total: Record<string, unknown> }>;
  by_agent: Array<{ agent_key: string | null; scope?: 'agent' | 'system_test' | 'unattributed'; call_count: number; usage: Record<string, unknown>; cost_total: Record<string, unknown> }>;
}

export interface LlmRunDetail {
  run: LlmRunSummary;
  calls: LlmCallRecord[];
  snapshot_ref?: { snapshot_id: string; model_config_hash?: string } | null;
  association_chain: Array<{
    call_id: string;
    attempt_index: number;
    retry_of_call_id: string | null;
    fallback_of_call_id: string | null;
    requested_model_id: string;
    actual_model_id: string | null;
    fallback_used: boolean;
    fallback_reason: string | null;
    status: string;
    error_type: string | null;
  }>;
}

export async function listLlmCalls(params: LlmObservabilityFilters & { limit?: number; offset?: number }): Promise<{ items: LlmCallRecord[]; total: number; limit: number; offset: number }> {
  const { data } = await client.get('/llm/calls', { params });
  return data;
}

export async function getLlmCostSummary(params: LlmObservabilityFilters): Promise<LlmCostSummary> {
  const { data } = await client.get('/llm/cost/summary', { params });
  return data;
}

export async function getLlmRunDetail(runId: string): Promise<LlmRunDetail> {
  const { data } = await client.get(`/llm/runs/${runId}`);
  return data;
}

export async function exportLlmCallsCsv(params: LlmObservabilityFilters): Promise<Blob> {
  const { data } = await client.get('/llm/calls/export', { params, responseType: 'blob' });
  return data as Blob;
}

export async function exportLlmRunsCsv(params: LlmObservabilityFilters): Promise<Blob> {
  const { data } = await client.get('/llm/runs/export', { params, responseType: 'blob' });
  return data as Blob;
}
