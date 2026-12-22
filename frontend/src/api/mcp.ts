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
}

export interface CreateMcpKeyResponse extends McpKey {
  /** 原始密钥，仅在创建时返回一次 */
  raw_key: string;
}

export interface McpAuditLog {
  entry_id: string;
  tool_name: string;
  sanitized_arguments: Record<string, unknown>;
  result_summary: string;
  duration_ms: number;
  success: boolean;
  error_message: string | null;
  timestamp: string;
  key_id: string;
  key_name: string;
  request_id?: string;
}

export async function listMcpKeys(): Promise<{ keys: McpKey[]; total?: number }> {
  const { data } = await client.get('/mcp/keys');
  return data;
}

export async function createMcpKey(
  name: string,
  projectId: string,
  scopes: string[] = ['read'],
  role: 'admin' | 'pm' | 'dev' = 'pm',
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

export async function getMcpAudit(params?: { tool_name?: string; key_id?: string; limit?: number }): Promise<{ entries: McpAuditLog[]; total: number }> {
  const { data } = await client.get('/mcp/audit', { params });
  return data;
}

export async function getMcpConfig(): Promise<Record<string, unknown>> {
  const { data } = await client.get('/mcp/config');
  return data;
}
