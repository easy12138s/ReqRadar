import client from './client';

export interface McpKey {
  id: number;
  name: string;
  key_prefix: string;
  scopes: string[];
  is_active: boolean;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
  /** 仅在创建时返回完整密钥 */
  full_key?: string;
}

export interface McpAuditLog {
  id: number;
  access_key_id: number | null;
  tool_name: string;
  arguments_json: Record<string, unknown>;
  result_summary: string;
  duration_ms: number;
  success: boolean;
  error_message: string | null;
  created_at: string;
}

export async function listMcpKeys(): Promise<{ items: McpKey[] }> {
  const { data } = await client.get('/mcp/keys');
  return data;
}

export async function createMcpKey(name: string, scopes: string[] = ['read']): Promise<McpKey> {
  const { data } = await client.post<McpKey>('/mcp/keys', { name, scopes });
  return data;
}

export async function revokeMcpKey(keyId: number): Promise<{ message: string }> {
  const { data } = await client.post(`/mcp/keys/${keyId}/revoke`);
  return data;
}

export async function getMcpAudit(params?: { tool_name?: string; key_id?: string; limit?: number }): Promise<{ items: McpAuditLog[]; total: number }> {
  const { data } = await client.get('/mcp/audit', { params });
  return data;
}

export async function getMcpConfig(): Promise<Record<string, unknown>> {
  const { data } = await client.get('/mcp/config');
  return data;
}
