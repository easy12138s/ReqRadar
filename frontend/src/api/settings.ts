import client from './client';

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

/**
 * 测试 LLM 服务连通性
 * @param config LLM 接入配置
 * @returns 测试结果，包含 ok 标志、message 提示和可选的延迟
 */
export async function testLlmConnection(config: LlmTestConfig): Promise<LlmTestResult> {
  const { data } = await client.post<LlmTestResult>('/settings/llm/test', config);
  return data;
}
