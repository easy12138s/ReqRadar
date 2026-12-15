import client from './client';

export interface BasicSettings {
  system_name: string;
  data_path: string;
  log_level: string;
  max_concurrency: number;
  auto_save_interval: number;
}

export interface LlmSettings {
  provider: string;
  model: string;
  base_url: string;
  temperature: number;
  max_tokens: number;
  api_key_configured: boolean;
  api_key_source: string;
}

export interface AuditSettings {
  retention_days: number;
}

export interface McpServiceStatus {
  available: boolean;
  mcp_running: boolean;
  mcp_host: string | null;
  mcp_port: number | null;
  mcp_path: string | null;
  transport: string | null;
  key_count: number;
  error?: string;
}

export interface SettingsResponse {
  basic: BasicSettings;
  llm: LlmSettings;
  audit: AuditSettings;
  mcp: McpServiceStatus;
}

export interface UpdateSettingsRequest {
  basic?: Omit<BasicSettings, never>;
  llm?: {
    provider: string;
    model: string;
    base_url: string;
    api_key?: string;
    temperature: number;
    max_tokens: number;
  };
  audit?: AuditSettings;
}

/** LLM 测试连接请求配置 */
export interface LlmTestConfig {
  provider: string;
  base_url: string;
  api_key: string;
  model: string;
}

/** LLM 测试连接响应 */
export interface LlmTestResult {
  ok: boolean;
  message: string;
  latency_ms?: number;
}

export async function getSettings(): Promise<SettingsResponse> {
  const { data } = await client.get<SettingsResponse>('/settings');
  return data;
}

export async function updateSettings(payload: UpdateSettingsRequest): Promise<SettingsResponse> {
  const { data } = await client.put<SettingsResponse>('/settings', payload);
  return data;
}

export async function restartMcpServer(): Promise<{ restarted: boolean; mcp_running: boolean }> {
  const { data } = await client.post('/mcp/restart');
  return data;
}

/**
 * 测试 LLM 服务连通性
 * @param config LLM 接入配置（api_key 留空时后端回退环境变量密钥）
 */
export async function testLlmConnection(config: LlmTestConfig): Promise<LlmTestResult> {
  const { data } = await client.post<LlmTestResult>('/settings/llm/test', config);
  return data;
}
