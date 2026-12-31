import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const listCalls = vi.fn();
const costSummary = vi.fn();
const runDetail = vi.fn();
const exportCalls = vi.fn();
const exportRuns = vi.fn();

vi.mock('@/api/llmAdmin', () => ({
  listLlmCalls: (...a: unknown[]) => listCalls(...a),
  getLlmCostSummary: (...a: unknown[]) => costSummary(...a),
  getLlmRunDetail: (...a: unknown[]) => runDetail(...a),
  exportLlmCallsCsv: (...a: unknown[]) => exportCalls(...a),
  exportLlmRunsCsv: (...a: unknown[]) => exportRuns(...a),
}));

import LlmObservabilityPage from '@/pages/LlmObservabilityPage';

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const call = {
  call_id: 'call-1', run_id: 'run-1', task_type: 'requirement_analysis', session_id: 's-1',
  step_index: 1, attempt_index: 0, retry_of_call_id: null, fallback_of_call_id: null,
  call_snapshot_id: 'snap-1', agent_key: 'default', requested_model_id: 'm1', actual_model_id: 'm1',
  status: 'success', error_type: null, error_code: null, error_message: null,
  usage: { input_tokens: 10, output_tokens: 5, cached_input_tokens: null, reasoning_tokens: null, total_tokens: 15 },
  cache: {}, latency_ms: 12, ttft_ms: null, ttft_source: null, currency: 'CNY', total_cost: 0.1,
  cost_source: 'estimated', fallback_used: false, fallback_reason: null, degraded_params: {},
  created_at: '2026-01-01T00:00:00Z', snapshot_ref: { snapshot_id: 'snap-1', model_config_hash: 'h1' },
};

describe('LlmObservabilityPage', () => {
  beforeEach(() => {
    for (const fn of [listCalls, costSummary, runDetail, exportCalls, exportRuns]) fn.mockReset();
    listCalls.mockResolvedValue({ items: [call], total: 1, limit: 20, offset: 0 });
    costSummary.mockResolvedValue({
      call_count: 1, retry_count: 0, fallback_count: 0, unpriced_call_count: 2,
      usage: { input_tokens: 10, output_tokens: 5, total_tokens: 15 },
      cost_total: { CNY: { estimated: 0.1, provider_reported: 0 }, USD: { estimated: 0, provider_reported: 0.2 }, unpriced_call_count: 2 },
      buckets: { CNY: { estimated: 0.1, provider_reported: 0 }, USD: { estimated: 0, provider_reported: 0.2 } },
      by_currency: [],
      by_project: [{ project_id: 'p-1', call_count: 1, usage: {}, cost_total: { CNY: { estimated: 0.1, provider_reported: 0 }, unpriced_call_count: 0 } }],
      by_agent: [
        { agent_key: 'default', call_count: 1, usage: {}, cost_total: { USD: { estimated: 0, provider_reported: 0.2 }, unpriced_call_count: 0 } },
        { agent_key: null, scope: 'system_test', call_count: 1, usage: {}, cost_total: { CNY: { estimated: 0.01, provider_reported: 0 }, unpriced_call_count: 0 } },
      ],
    });
    runDetail.mockResolvedValue({
      run: {
        run_id: 'run-1', session_id: 's-1', task_type: 'requirement_analysis', project_id: 'p-1',
        agent_key: 'default', agent_version: 1, profile_version: 2, status: 'failed', model: 'm1',
        failure_reason: 'timeout', error_code: 'timeout_error', call_count: 2, retry_count: 1, fallback_count: 1,
        usage: { input_tokens: 10, output_tokens: 5, total_tokens: 15 }, cost_total: { unpriced_call_count: 0 }, duration_ms: 100,
        run_snapshot_id: 'snap-run', created_at: '2026-01-01T00:00:00Z',
      },
      calls: [call],
      snapshot_ref: { snapshot_id: 'snap-run' },
      association_chain: [
        { call_id: 'call-1', attempt_index: 0, retry_of_call_id: null, fallback_of_call_id: null, requested_model_id: 'm1', actual_model_id: 'm1', fallback_used: false, fallback_reason: null, status: 'error', error_type: 'timeout_error' },
        { call_id: 'call-2', attempt_index: 0, retry_of_call_id: null, fallback_of_call_id: 'call-1', requested_model_id: 'm1', actual_model_id: 'm2', fallback_used: true, fallback_reason: 'timeout_error', status: 'success', error_type: null },
      ],
    });
    exportCalls.mockResolvedValue(new Blob(['call_id\ncall-1'], { type: 'text/csv' }));
    exportRuns.mockResolvedValue(new Blob(['run_id\nrun-1'], { type: 'text/csv' }));
    if (!URL.createObjectURL) URL.createObjectURL = vi.fn();
    URL.createObjectURL = vi.fn(() => 'blob:mock');
    URL.revokeObjectURL = vi.fn();
  });

  it('renders call records and multi-currency cost buckets without summing currencies', async () => {
    wrap(<LlmObservabilityPage />);
    expect(await screen.findByText(/共 1 条/)).toBeInTheDocument();
    expect(screen.getAllByText(/CNY：估算 0\.1 \/ 供应商标报 0/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/USD：估算 0 \/ 供应商标报 0\.2/).length).toBeGreaterThan(0);
    expect(screen.getByText(/未计价调用 2/)).toBeInTheDocument();
    expect(screen.getByText(/输入 10 \/ 输出 5/)).toBeInTheDocument();
    expect(screen.getByText('系统测试')).toBeInTheDocument();
    expect(screen.queryByText(/legacy/)).not.toBeInTheDocument();
    expect(screen.queryByText(/sk-secret/)).not.toBeInTheDocument();
  });

  it('applies filters, exports csv and opens run detail chain', async () => {
    const user = userEvent.setup();
    wrap(<LlmObservabilityPage />);
    await screen.findByText(/共 1 条/);
    await user.type(screen.getByLabelText(/Agent key/), 'default');
    await user.selectOptions(screen.getByLabelText(/^task_type/), 'requirement_analysis');
    await user.selectOptions(screen.getByLabelText(/^状态/), 'success');
    await user.click(screen.getByRole('button', { name: '查询' }));
    await waitFor(() => expect(listCalls).toHaveBeenLastCalledWith(expect.objectContaining({ agent_key: 'default', task_type: 'requirement_analysis', status: 'success', limit: 20, offset: 0 })));

    await user.click(screen.getByRole('button', { name: '导出调用 CSV' }));
    await waitFor(() => expect(exportCalls).toHaveBeenCalledWith(expect.objectContaining({ agent_key: 'default', task_type: 'requirement_analysis' })));
    await user.click(screen.getByRole('button', { name: '导出 run 汇总 CSV' }));
    await waitFor(() => expect(exportRuns).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: '查看 run' }));
    const region = await screen.findByRole('region', { name: 'Run 详情' });
    expect(region).toHaveTextContent('m1 → m2');
    expect(region).toHaveTextContent('主备自 call-1');
    expect(region).toHaveTextContent('timeout_error');
  });
});
