import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const listProviders = vi.fn();
const createProvider = vi.fn();
const testLlmConnection = vi.fn();
const updateProvider = vi.fn();
const updateProviderCredentials = vi.fn();
const enableProvider = vi.fn();
const disableProvider = vi.fn();
const deleteProvider = vi.fn();
const testProvider = vi.fn();
const listModels = vi.fn();
const getModel = vi.fn();
const createModel = vi.fn();
const updateModel = vi.fn();
const enableModel = vi.fn();
const disableModel = vi.fn();
const deleteModel = vi.fn();
const testModelCapability = vi.fn();
const createPricing = vi.fn();

vi.mock('@/api/settings', () => ({
  testLlmConnection: (...a: unknown[]) => testLlmConnection(...a),
}));

vi.mock('@/api/llmAdmin', () => ({
  listLlmProviders: (...a: unknown[]) => listProviders(...a),
  createLlmProvider: (...a: unknown[]) => createProvider(...a),
  updateLlmProvider: (...a: unknown[]) => updateProvider(...a),
  updateLlmProviderCredentials: (...a: unknown[]) => updateProviderCredentials(...a),
  enableLlmProvider: (...a: unknown[]) => enableProvider(...a),
  disableLlmProvider: (...a: unknown[]) => disableProvider(...a),
  deleteLlmProvider: (...a: unknown[]) => deleteProvider(...a),
  testLlmProvider: (...a: unknown[]) => testProvider(...a),
  listLlmModels: (...a: unknown[]) => listModels(...a),
  getLlmModel: (...a: unknown[]) => getModel(...a),
  createLlmModel: (...a: unknown[]) => createModel(...a),
  updateLlmModel: (...a: unknown[]) => updateModel(...a),
  enableLlmModel: (...a: unknown[]) => enableModel(...a),
  disableLlmModel: (...a: unknown[]) => disableModel(...a),
  deleteLlmModel: (...a: unknown[]) => deleteModel(...a),
  testLlmModelCapability: (...a: unknown[]) => testModelCapability(...a),
  createLlmPricing: (...a: unknown[]) => createPricing(...a),
}));

import LlmProvidersPage from '@/pages/LlmProvidersPage';
import LlmModelsPage from '@/pages/LlmModelsPage';
import LlmModelConfigPage from '@/pages/LlmModelConfigPage';

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const provider = {
  id: 'p-1', key: 'default', name: '默认 Provider', protocol: 'openai_compatible',
  base_url: 'https://api.example.com/v1', api_key_configured: true, api_key_masked: '****1234',
  last4: '1234', headers_configured: false, proxy_configured: false, delete_state: 'active', enabled: true, model_count: 1,
};
const model = {
  id: 'm-1', key: 'default-chat', provider_id: 'p-1', name: '默认模型', model_id: 'gpt-4o-mini',
  capabilities: { supports_tool_calling: true, structured_output_kind: 'prompt_json' },
  default_params: { temperature: 0.2, max_output_tokens: 4096 }, delete_state: 'active', enabled: true,
  pricing_snapshots: [
    { id: 'pr-1', model_id: 'm-1', currency: 'CNY', input_price_per_1k: 1, output_price_per_1k: 2, cached_input_price_per_1k: null, reasoning_price_per_1k: null, is_free: false, effective_from: '2026-01-01T00:00:00Z', effective_to: null },
  ],
};

describe('LlmProvidersPage', () => {
  beforeEach(() => {
    Object.values({ listProviders, createProvider, updateProvider, updateProviderCredentials, enableProvider, disableProvider, deleteProvider, testProvider }).forEach((fn) => fn.mockReset());
    listProviders.mockResolvedValue({ items: [provider], total: 1 });
    createProvider.mockResolvedValue({ ...provider, id: 'p-2', key: 'new', name: '新 Provider' });
    testProvider.mockResolvedValue({ ok: true, message: '连接成功', latency_ms: 12, run_id: 'run-12345678' });
  });

  it('lists providers with masked credentials and runs connection test', async () => {
    const user = userEvent.setup();
    wrap(<LlmProvidersPage />);
    expect(await screen.findByText('默认 Provider')).toBeInTheDocument();
    expect(screen.getByText('Key：****1234')).toBeInTheDocument();
    expect(screen.queryByText(/sk-secret/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '连接测试' }));
    await waitFor(() => expect(testProvider).toHaveBeenCalledWith('p-1'));
    expect(await screen.findByText(/连接成功/)).toBeInTheDocument();
  });

  it('creates provider with encrypted credential write-only payload', async () => {
    const user = userEvent.setup();
    wrap(<LlmProvidersPage />);
    await user.click(await screen.findByRole('button', { name: '新增 Provider' }));
    await user.type(screen.getByLabelText(/Key（稳定标识）/), 'p-new');
    await user.type(screen.getByLabelText(/^名称/), '新 Provider');
    await user.type(screen.getByLabelText(/Base URL/), 'https://api.example.com/v1');
    await user.type(screen.getByLabelText(/API Key/), 'sk-new-secret');
    await user.click(screen.getByRole('button', { name: '创建 Provider' }));
    await waitFor(() => expect(createProvider).toHaveBeenCalled());
    const payload = createProvider.mock.calls[0][0];
    expect(payload).toMatchObject({ key: 'p-new', name: '新 Provider', base_url: 'https://api.example.com/v1', api_key: 'sk-new-secret' });
  });
});

describe('LlmModelsPage', () => {
  beforeEach(() => {
    Object.values({ listProviders, createProvider, testLlmConnection, listModels, getModel, createModel, updateModel, enableModel, disableModel, deleteModel, testModelCapability, createPricing }).forEach((fn) => fn.mockReset());
    listProviders.mockResolvedValue({ items: [provider], total: 1 });
    listModels.mockResolvedValue({ items: [model], total: 1 });
    getModel.mockResolvedValue(model);
    testModelCapability.mockResolvedValue({ ok: true, message: '能力测试成功', latency_ms: 8, run_id: 'run-capability' });
    createPricing.mockResolvedValue({ id: 'pr-2' });
  });

  it('shows model capabilities, pricing snapshots and runs capability test', async () => {
    const user = userEvent.setup();
    wrap(<LlmModelsPage />);
    expect(await screen.findByText('默认模型')).toBeInTheDocument();
    expect(screen.getByText('结构化：prompt_json')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '能力测试' }));
    await waitFor(() => expect(testModelCapability).toHaveBeenCalledWith('m-1'));
    expect((await screen.findAllByText(/能力测试成功/)).length).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: '定价/详情' }));
    expect(await screen.findByText(/CNY/)).toBeInTheDocument();
    expect(screen.getByText(/输入 1 \/ 输出 2 每 1K token/)).toBeInTheDocument();
  });

  it('creates model with default prompt_json capability declaration', async () => {
    const user = userEvent.setup();
    createModel.mockResolvedValue({ ...model, id: 'm-2' });
    wrap(<LlmModelsPage />);
    await user.click(await screen.findByRole('button', { name: '新增 Model' }));
    await user.type(screen.getByLabelText(/Key（稳定标识/), 'm-new');
    await user.type(screen.getByLabelText(/显示名称/), '新模型');
    await user.type(screen.getByLabelText(/供应商模型 ID/), 'new-model');
    await user.selectOptions(screen.getByLabelText(/思考类型/), 'reasoning_effort');
    await user.type(screen.getByLabelText(/默认思考档位/), 'high');
    await user.type(screen.getByLabelText(/供应商允许的思考档位/), 'low, high, max');
    await user.click(screen.getByRole('button', { name: '创建 Model' }));
    await waitFor(() => expect(createModel).toHaveBeenCalled());
    const payload = createModel.mock.calls[0][0];
    expect(payload.capabilities).toMatchObject({
      structured_output_kind: 'prompt_json',
      supports_tool_calling: false,
      thinking_kind: 'reasoning_effort',
      provider_extensions: { reasoning_effort_values: ['low', 'high', 'max'] },
    });
    expect(payload.default_params).toMatchObject({ thinking: 'high' });
  });

  it('creates an inline OpenAI-compatible provider and tests connection in the model form', async () => {
    const user = userEvent.setup();
    listProviders.mockResolvedValue({ items: [], total: 0 });
    createProvider.mockResolvedValue({ ...provider, id: 'p-new', key: 'provider-new', name: 'new.example.com' });
    createModel.mockResolvedValue({ ...model, id: 'm-new' });
    testLlmConnection.mockResolvedValue({ ok: true, message: '连接成功', latency_ms: 5 });
    wrap(<LlmModelsPage />);
    await user.click(await screen.findByRole('button', { name: '新增 Model' }));
    await user.type(screen.getByLabelText(/接口地址/), 'https://new.example.com/v1');
    await user.type(screen.getByLabelText(/^API Key/), 'sk-new-key');
    await user.type(screen.getByLabelText(/显示名称/), '新模型');
    await user.type(screen.getByLabelText(/供应商模型 ID/), 'new-model');
    await user.click(screen.getByRole('button', { name: '测试连接' }));
    await waitFor(() => expect(testLlmConnection).toHaveBeenCalledWith(expect.objectContaining({
      base_url: 'https://new.example.com/v1',
      api_key: 'sk-new-key',
      model: 'new-model',
    })));
    await user.click(screen.getByRole('button', { name: '创建 Model' }));
    await waitFor(() => expect(createProvider).toHaveBeenCalled());
    await waitFor(() => expect(createModel).toHaveBeenCalled());
    expect(createModel.mock.calls[0][0]).toMatchObject({
      provider_id: 'p-new',
      name: '新模型',
      model_id: 'new-model',
    });
  });
});

describe('LlmModelConfigPage', () => {
  beforeEach(() => {
    Object.values({ listProviders, listModels, getModel }).forEach((fn) => fn.mockReset());
    listProviders.mockResolvedValue({ items: [provider], total: 1 });
    listModels.mockResolvedValue({ items: [model], total: 1 });
  });

  it('combines models and provider connections on one page', async () => {
    const user = userEvent.setup();
    wrap(<LlmModelConfigPage embedded />);
    expect(await screen.findByText('默认模型')).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: '供应商连接' }));
    expect(await screen.findByText('默认 Provider')).toBeInTheDocument();
  });
});
