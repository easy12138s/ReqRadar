import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getTraceMock = vi.fn();
vi.mock('@/api/execution', () => ({
  getSessionExecutionTrace: (...args: unknown[]) => getTraceMock(...args),
}));

import ExecutionTracePanel from '@/components/analysis/ExecutionTracePanel';

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ExecutionTracePanel sessionId="s-1" />
    </QueryClientProvider>,
  );
}

describe('ExecutionTracePanel', () => {
  beforeEach(() => {
    getTraceMock.mockReset();
  });

  it('shows run summary, currency cost buckets and fallback chain', async () => {
    getTraceMock.mockResolvedValue({
      session_id: 's-1',
      total: 1,
      runs: [
        {
          run_id: 'run-1', session_id: 's-1', task_type: 'requirement_analysis', status: 'succeeded',
          model: 'fallback-model', agent_key: 'default', agent_version: 1, profile_version: 2,
          call_count: 2, retry_count: 1, fallback_count: 1,
          usage: { input_tokens: 100, output_tokens: 20, cached_input_tokens: 10, reasoning_tokens: null, total_tokens: 120 },
          cost_total: { CNY: { estimated: 0.12, provider_reported: 0 }, USD: { estimated: 0, provider_reported: 0.05 }, unpriced_call_count: 1 },
          duration_ms: 1500, failure_reason: null, error_code: null,
          run_snapshot_id: 'snap-run-123456', started_at: null, finished_at: null, created_at: null,
          snapshot_ref: { snapshot_id: 'snap-run-123456', model_config_hash: 'hash-run-123456' },
          calls: [
            {
              call_id: 'call-1', run_id: 'run-1', task_type: 'requirement_analysis', session_id: 's-1',
              step_index: 1, attempt_index: 0, retry_of_call_id: null, fallback_of_call_id: null,
              call_snapshot_id: 'snap-call-1', requested_model_id: 'primary-model', actual_model_id: 'primary-model',
              status: 'error', error_type: 'timeout_error', error_code: 'timeout_error', error_message: 'timeout',
              usage: { input_tokens: 50, output_tokens: 0, total_tokens: 50 }, cache: {}, latency_ms: 500,
              ttft_ms: null, ttft_source: null, currency: 'CNY', total_cost: 0.12, cost_source: 'estimated',
              fallback_used: false, fallback_reason: null, degraded_params: {},
              snapshot_ref: { snapshot_id: 'snap-call-1', model_config_hash: 'hash-1' },
            },
            {
              call_id: 'call-2', run_id: 'run-1', task_type: 'requirement_analysis', session_id: 's-1',
              step_index: 1, attempt_index: 0, retry_of_call_id: null, fallback_of_call_id: 'call-1',
              call_snapshot_id: 'snap-call-2', requested_model_id: 'primary-model', actual_model_id: 'fallback-model',
              status: 'success', error_type: null, error_code: null, error_message: null,
              usage: { input_tokens: 50, output_tokens: 20, total_tokens: 70 }, cache: {}, latency_ms: 300,
              ttft_ms: 100, ttft_source: 'provider_reported', currency: 'USD', total_cost: 0.05, cost_source: 'provider_reported',
              fallback_used: true, fallback_reason: 'timeout_error', degraded_params: {},
              snapshot_ref: { snapshot_id: 'snap-call-2', model_config_hash: 'hash-2' },
            },
          ],
        },
      ],
    });
    renderPanel();
    expect((await screen.findAllByText('requirement_analysis')).length).toBeGreaterThan(0);
    expect(screen.getByText(/Agent default v1/)).toBeInTheDocument();
    expect(screen.getByText(/CNY：估算 0\.120000/)).toBeInTheDocument();
    expect(screen.getByText(/USD：供应商标报 0\.050000/)).toBeInTheDocument();
    expect(screen.getByText(/未计价 1 次/)).toBeInTheDocument();
    expect(screen.getByText(/primary-model → fallback-model/)).toBeInTheDocument();
    expect(screen.getByText(/切换自 call-1/)).toBeInTheDocument();
    expect(screen.getByText(/主备切换 · timeout_error/)).toBeInTheDocument();
    expect(screen.getByText(/TTFT 100 ms \(provider_reported\)/)).toBeInTheDocument();
    expect(screen.getAllByText(/快照：/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/sk-secret/)).not.toBeInTheDocument();
  });

  it('renders empty state for sessions without run records', async () => {
    getTraceMock.mockResolvedValue({ session_id: 's-old', runs: [], total: 0 });
    renderPanel();
    expect(await screen.findByText('暂无执行记录')).toBeInTheDocument();
  });
});
