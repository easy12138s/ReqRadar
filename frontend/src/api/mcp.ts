import client from './client';

export interface McpKey {
  key_id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  status: 'active' | 'revoked' | string;
  is_active: boolean;
  user_id?: string | null;
  project_id?: string | null;
  role?: string;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
  call_count?: number;
  error_count?: number;
  degraded_count?: number;
  last_call_at?: string | null;
}

export interface CreateMcpKeyResponse extends McpKey {
  /** 原始密钥，仅在创建/轮换时返回一次 */
  raw_key: string;
}

export interface McpAuditLog {
  entry_id: string;
  tool_name: string;
  sanitized_arguments: Record<string, unknown>;
  result_summary: string;
  duration_ms: number;
  success: boolean;
  outcome?: 'success' | 'degraded' | 'error' | string;
  error_code?: string;
  error_message: string | null;
  timestamp: string;
  key_id: string;
  key_name: string;
  request_id?: string;
  trace_id?: string;
  project_id?: string;
  response_chars?: number;
  returned_count?: number;
  degraded_reason?: string;
  detail?: Record<string, unknown>;
}

export interface McpAuditResponse {
  entries: McpAuditLog[];
  total: number;
  limit?: number;
  offset?: number;
  has_more?: boolean;
}

export interface McpConfig {
  mcp_running: boolean;
  auth_enabled?: boolean;
  mcp_host?: string;
  mcp_port?: number;
  mcp_path?: string;
  transport?: string;
  key_count?: number;
  active_key_count?: number;
  tool_count?: number;
  deprecated_tool_count?: number;
}

export interface McpToolSpec {
  name: string;
  category: string;
  category_label: string;
  description: string;
  scopes: string[];
  roles: string[];
  visibility: string;
  deprecated: boolean;
  default_visible: boolean;
  examples: Record<string, unknown>[];
  output_profile: string;
  input_schema: Record<string, unknown>;
}

export interface McpDurationStats {
  mean_ms?: number | null;
  p50_ms?: number | null;
  p95_ms?: number | null;
  p99_ms?: number | null;
  max_ms?: number | null;
  total?: number;
  success?: number;
  degraded?: number;
  error?: number;
  success_rate?: number;
  error_rate?: number;
  degraded_rate?: number;
  mean_response_chars?: number | null;
  mean_returned_count?: number | null;
}

export interface McpOverviewResponse {
  window: string;
  start: string;
  end: string;
  current: McpDurationStats;
  previous: McpDurationStats;
  by_tool: Array<McpDurationStats & { tool_name: string }>;
  by_key: Array<McpDurationStats & { key_id: string; key_name: string }>;
  series: Array<{
    ts: string;
    calls: number;
    calls_per_min: number;
    success: number;
    degraded: number;
    error: number;
    p50_ms?: number | null;
    p95_ms?: number | null;
    p99_ms?: number | null;
  }>;
  sampler_running?: boolean;
  service?: {
    mcp_running: boolean;
    auth_enabled: boolean;
    mcp_host: string;
    mcp_port: number;
    mcp_path: string;
    transport: string;
    key_count: number;
    active_key_count: number;
    uptime_seconds: number;
  };
  metrics?: {
    timestamp: string;
    gateway: Record<string, unknown>;
    knowledge: Record<string, unknown>;
    embedding: Record<string, unknown>;
    degraded_services: string[];
  };
}

export interface McpSearchPerformanceResponse {
  window: string;
  start: string;
  end: string;
  current: {
    overall: McpDurationStats;
    by_tool: Record<string, McpDurationStats>;
    phases: Record<string, { sample_count: number; p50_ms: number | null; p95_ms: number | null }>;
    series: Array<{
      bucket_start: string;
      sample_count: number;
      p50_ms: number | null;
      p95_ms: number | null;
    }>;
  };
  previous: { overall: McpDurationStats };
  slow_calls: Array<{
    timestamp: string;
    request_id: string;
    trace_id: string;
    key_id: string;
    key_name: string;
    tool_name: string;
    outcome: string;
    duration_ms: number;
    response_chars: number;
    returned_count: number;
    candidates_total?: number | null;
    returned?: number | null;
    degraded_reason?: string | null;
    rerank_status?: string | null;
    search_timing_ms?: Record<string, number | null> | null;
    error_code?: string | null;
    error_message?: string | null;
  }>;
}

export async function listMcpKeys(): Promise<{ keys: McpKey[]; total?: number }> {
  const { data } = await client.get('/mcp/keys');
  return data;
}

export async function createMcpKey(
  name: string,
  projectId: string,
  scopes: string[] = ['read'],
  role: 'admin' | 'pm' | 'dev' = 'dev',
): Promise<CreateMcpKeyResponse> {
  const { data } = await client.post<CreateMcpKeyResponse>('/mcp/keys', {
    name,
    project_id: projectId,
    scopes,
    role,
  });
  return data;
}

export async function revokeMcpKey(keyId: string): Promise<{ revoked: boolean; key_id: string }> {
  const { data } = await client.post(`/mcp/keys/${keyId}/revoke`);
  return data;
}

export async function rotateMcpKey(keyId: string): Promise<CreateMcpKeyResponse> {
  const { data } = await client.post<CreateMcpKeyResponse>(`/mcp/keys/${keyId}/rotate`);
  return data;
}

export async function getMcpAudit(params?: {
  tool_name?: string;
  key_id?: string;
  outcome?: string;
  status?: string;
  request_id?: string;
  q?: string;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}): Promise<McpAuditResponse> {
  const { data } = await client.get('/mcp/audit', { params });
  return data;
}

export async function getMcpConfig(): Promise<McpConfig> {
  const { data } = await client.get('/mcp/config');
  return data;
}

export async function getMcpTools(): Promise<{ tools: McpToolSpec[]; total: number }> {
  const { data } = await client.get('/mcp/tools');
  return data;
}

export async function getMcpMonitorOverview(window: string): Promise<McpOverviewResponse> {
  const { data } = await client.get('/mcp/monitor/overview', { params: { window } });
  return data;
}

export async function getMcpMonitorSearchPerformance(
  window: string,
  slowLimit = 20,
): Promise<McpSearchPerformanceResponse> {
  const { data } = await client.get('/mcp/monitor/search-performance', {
    params: { window, slow_limit: slowLimit },
  });
  return data;
}

export async function getMcpMonitorRecent(limit = 20): Promise<{ calls: McpAuditLog[] }> {
  const { data } = await client.get('/mcp/monitor/recent', { params: { limit } });
  return data;
}
