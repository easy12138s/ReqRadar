import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const listProfiles = vi.fn();
const createProfile = vi.fn();
const updateProfile = vi.fn();
const deleteProfile = vi.fn();
const listProfileVersions = vi.fn();
const rollbackProfile = vi.fn();
const listAgents = vi.fn();
const createAgent = vi.fn();
const updateAgent = vi.fn();
const deleteAgent = vi.fn();
const listAgentVersions = vi.fn();
const rollbackAgent = vi.fn();
const previewAgent = vi.fn();
const listModels = vi.fn();
const listTools = vi.fn();

vi.mock('@/api/llmAdmin', () => ({
  listLlmProfiles: (...a: unknown[]) => listProfiles(...a),
  createLlmProfile: (...a: unknown[]) => createProfile(...a),
  updateLlmProfile: (...a: unknown[]) => updateProfile(...a),
  deleteLlmProfile: (...a: unknown[]) => deleteProfile(...a),
  listLlmProfileVersions: (...a: unknown[]) => listProfileVersions(...a),
  rollbackLlmProfile: (...a: unknown[]) => rollbackProfile(...a),
  listLlmAgents: (...a: unknown[]) => listAgents(...a),
  createLlmAgent: (...a: unknown[]) => createAgent(...a),
  updateLlmAgent: (...a: unknown[]) => updateAgent(...a),
  deleteLlmAgent: (...a: unknown[]) => deleteAgent(...a),
  listLlmAgentVersions: (...a: unknown[]) => listAgentVersions(...a),
  rollbackLlmAgent: (...a: unknown[]) => rollbackAgent(...a),
  previewLlmAgent: (...a: unknown[]) => previewAgent(...a),
  listLlmModels: (...a: unknown[]) => listModels(...a),
  listLlmTools: (...a: unknown[]) => listTools(...a),
}));

import LlmProfilesPage from '@/pages/LlmProfilesPage';
import LlmAgentsPage from '@/pages/LlmAgentsPage';

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const modelA = { id: 'm-1', key: 'm-a', provider_id: 'p-1', name: '主模型', model_id: 'model-a', capabilities: { supports_tool_calling: true }, default_params: {}, delete_state: 'active', enabled: true };
const modelB = { id: 'm-2', key: 'm-b', provider_id: 'p-1', name: '备用模型', model_id: 'model-b', capabilities: { supports_tool_calling: true }, default_params: {}, delete_state: 'active', enabled: true };
const profile = {
  id: 'pf-1', key: 'default', name: '默认 Profile', description: null, primary_model_id: 'm-1', fallback_model_id: 'm-2',
  params: { temperature: 0.2 }, budget: { CNY: 10 }, timeout_ms: 120000, retry_policy: { max_retries: 2, backoff_base_ms: 500 }, version: 2, enabled: true,
};
const agent = {
  id: 'ag-1', key: 'default', name: '默认 Agent', role: 'requirement_analysis', system_prompt: 'prompt',
  profile_id: 'pf-1', context_config: {}, tools: ['read_file'], tools_mode: 'intersect', run_params: {},
  output_constraints: {}, allowed_override_fields: ['temperature'], version: 2, enabled: true,
};
const tools = [
  { name: 'read_file', description: '读取文件', parameters_schema: {}, required_permissions: ['read:code'] },
  { name: 'search_code', description: '搜索代码', parameters_schema: {}, required_permissions: ['read:code'] },
];

function resetAll() {
  for (const fn of [listProfiles, createProfile, updateProfile, deleteProfile, listProfileVersions, rollbackProfile, listAgents, createAgent, updateAgent, deleteAgent, listAgentVersions, rollbackAgent, previewAgent, listModels, listTools]) fn.mockReset();
}

describe('LlmProfilesPage', () => {
  beforeEach(() => {
    resetAll();
    listModels.mockResolvedValue({ items: [modelA, modelB], total: 2 });
    listProfiles.mockResolvedValue({ items: [profile], total: 1, limit: 50, offset: 0 });
    createProfile.mockResolvedValue({ ...profile, id: 'pf-2' });
    listProfileVersions.mockResolvedValue({
      items: [
        { id: 'v1', target_type: 'agent_profile', target_id: 'pf-1', target_key: 'default', version: 1, full_snapshot_json: {}, diff_json: {}, change_summary: '创建', created_by: 'admin', created_at: '2026-01-01' },
        { id: 'v2', target_type: 'agent_profile', target_id: 'pf-1', target_key: 'default', version: 2, full_snapshot_json: {}, diff_json: {}, change_summary: '更新', created_by: 'admin', created_at: '2026-01-02' },
      ],
      total: 2,
    });
    rollbackProfile.mockResolvedValue({ ...profile, version: 3 });
  });

  it('lists profiles and creates one with model/budget/retry policy', async () => {
    const user = userEvent.setup();
    wrap(<LlmProfilesPage />);
    expect(await screen.findByText('默认 Profile')).toBeInTheDocument();
    expect(screen.getByText('主模型：主模型')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '新增 Profile' }));
    await user.type(screen.getByLabelText(/Key（稳定标识）/), 'p-new');
    await user.type(screen.getByLabelText(/^名称/), '新 Profile');
    await user.selectOptions(screen.getByLabelText(/主模型/), 'm-1');
    await user.selectOptions(screen.getByLabelText(/备用模型/), 'm-2');
    await user.type(screen.getByLabelText(/预算上限/), '3');
    await user.type(screen.getByLabelText(/默认思考档位/), 'high');
    await user.click(screen.getByRole('button', { name: '创建 Profile' }));
    await waitFor(() => expect(createProfile).toHaveBeenCalled());
    expect(createProfile.mock.calls[0][0]).toMatchObject({
      key: 'p-new', name: '新 Profile', primary_model_id: 'm-1', fallback_model_id: 'm-2', budget: { CNY: 3 }, params: { thinking: 'high' },
    });
  });

  it('preserves unedited params, retry fields and budget currencies when editing', async () => {
    const user = userEvent.setup();
    const richProfile = {
      ...profile,
      params: { temperature: 0.2, top_p: 0.9, capability_policy: 'auto_fallback' },
      budget: { CNY: 10, USD: 5 },
      retry_policy: { max_retries: 2, backoff_base_ms: 500, backoff_max_ms: 8000 },
    };
    listProfiles.mockResolvedValue({ items: [richProfile], total: 1, limit: 50, offset: 0 });
    updateProfile.mockResolvedValue({ ...richProfile, name: '改名 Profile' });
    wrap(<LlmProfilesPage />);
    await screen.findByText('默认 Profile');
    await user.click(screen.getByRole('button', { name: '编辑' }));
    const nameInput = screen.getByLabelText(/^名称/);
    await user.clear(nameInput);
    await user.type(nameInput, '改名 Profile');
    await user.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(updateProfile).toHaveBeenCalled());
    const [profileId, payload] = updateProfile.mock.calls[0];
    expect(profileId).toBe('pf-1');
    expect(payload).toMatchObject({
      name: '改名 Profile',
      params: { temperature: 0.2, top_p: 0.9, capability_policy: 'auto_fallback' },
      budget: { CNY: 10, USD: 5 },
      retry_policy: { max_retries: 2, backoff_base_ms: 500, backoff_max_ms: 8000 },
    });
  });

  it('shows version history and rolls back to an older version', async () => {
    const user = userEvent.setup();
    wrap(<LlmProfilesPage />);
    await screen.findByText('默认 Profile');
    await user.click(screen.getByRole('button', { name: '版本历史' }));
    const region = await screen.findByRole('region', { name: 'Profile 版本历史' });
    expect(within(region).getByText('v1')).toBeInTheDocument();
    const rollbackButtons = within(region).getAllByRole('button', { name: '回滚到此版本' });
    await user.click(rollbackButtons[1]);
    await waitFor(() => expect(rollbackProfile).toHaveBeenCalledWith('pf-1', 1));
  });
});

describe('LlmAgentsPage', () => {
  beforeEach(() => {
    resetAll();
    listAgents.mockResolvedValue({ items: [agent], total: 1, limit: 50, offset: 0 });
    listProfiles.mockResolvedValue({ items: [profile], total: 1, limit: 50, offset: 0 });
    listTools.mockResolvedValue({ items: tools, total: 2 });
    createAgent.mockResolvedValue({ ...agent, id: 'ag-2' });
    listAgentVersions.mockResolvedValue({
      items: [{ id: 'v1', target_type: 'agent', target_id: 'ag-1', target_key: 'default', version: 1, full_snapshot_json: {}, diff_json: {}, change_summary: '创建', created_by: 'admin', created_at: '2026-01-01' }],
      total: 1,
    });
    previewAgent.mockResolvedValue({ effective_params: { model_id: 'model-a', system_prompt: '[agent]' }, tools: ['read_file'], config_resolution_trace: {} });
    rollbackAgent.mockResolvedValue({ ...agent, version: 3 });
  });

  it('lists agents, creates with internal tool whitelist and shows manifest tools', async () => {
    const user = userEvent.setup();
    wrap(<LlmAgentsPage />);
    expect(await screen.findByText('默认 Agent')).toBeInTheDocument();
    expect(screen.getByText('工具：read_file')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '新增 Agent' }));
    expect(screen.getByText('工具白名单（来自内部 ToolRegistry，MCP 目录不参与校验；未勾选表示禁止调用任何工具）')).toBeInTheDocument();
    expect(screen.getByText('search_code')).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Key（创建后不可变）/), 'ag-new');
    await user.type(screen.getByLabelText(/^名称/), '新 Agent');
    await user.click(screen.getByLabelText(/read_file/));
    await user.click(screen.getByLabelText(/search_code/));
    await user.click(screen.getByLabelText(/temperature/));
    await user.click(screen.getByRole('button', { name: '创建 Agent' }));
    await waitFor(() => expect(createAgent).toHaveBeenCalled());
    expect(createAgent.mock.calls[0][0]).toMatchObject({
      key: 'ag-new', name: '新 Agent', tools: ['read_file', 'search_code'], allowed_override_fields: ['temperature'],
    });
  });

  it('previews effective config and rolls back versions', async () => {
    const user = userEvent.setup();
    wrap(<LlmAgentsPage />);
    await screen.findByText('默认 Agent');
    await user.click(screen.getByRole('button', { name: '预览生效配置' }));
    const preview = await screen.findByRole('region', { name: 'Agent 生效配置预览' });
    expect(preview).toHaveTextContent('model-a');
    await user.click(screen.getByRole('button', { name: '版本历史' }));
    const history = await screen.findByRole('region', { name: 'Agent 版本历史' });
    expect(within(history).getByText('v1')).toBeInTheDocument();
    await user.click(within(history).getByRole('button', { name: '回滚到此版本' }));
    await waitFor(() => expect(rollbackAgent).toHaveBeenCalledWith('ag-1', 1));
  });
});
