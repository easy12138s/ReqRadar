import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Download, Search } from 'lucide-react';
import {
  exportLlmCallsCsv,
  exportLlmRunsCsv,
  getLlmCostSummary,
  getLlmRunDetail,
  listLlmCalls,
  type LlmCallRecord,
  type LlmObservabilityFilters,
} from '@/api/llmAdmin';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import StatusBadge from '@/components/ui/StatusBadge';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';

const TASK_TYPES = ['requirement_analysis', 'report_generation', 'capability_test', 'connection_test'];
const PAGE_SIZE = 20;

const EMPTY_FILTERS = {
  agent_key: '',
  model: '',
  project_id: '',
  task_type: '',
  status: '',
  start_time: '',
  end_time: '',
};

function triggerBlobDownload(blob: Blob, filename: string) {
  if (typeof URL.createObjectURL !== 'function') return;
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function tokens(usage: Record<string, unknown> | undefined): string {
  const u = usage ?? {};
  return `输入 ${u.input_tokens ?? '—'} / 输出 ${u.output_tokens ?? '—'} / 缓存 ${u.cached_input_tokens ?? '—'} / 推理 ${u.reasoning_tokens ?? '—'} / 合计 ${u.total_tokens ?? '—'}`;
}

function formatCurrencyBuckets(buckets: Record<string, { estimated: number; provider_reported: number }>): string[] {
  return Object.entries(buckets).map(([currency, bucket]) => `${currency}：估算 ${bucket.estimated ?? 0} / 供应商标报 ${bucket.provider_reported ?? 0}`);
}

export default function LlmObservabilityPage({ embedded = false }: { embedded?: boolean }) {
  const [form, setForm] = useState(EMPTY_FILTERS);
  const [filters, setFilters] = useState<LlmObservabilityFilters>({});
  const [page, setPage] = useState(1);
  const [runId, setRunId] = useState<string | null>(null);
  const [exportError, setExportError] = useState('');

  const queryParams = useMemo(
    () => ({ ...filters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }),
    [filters, page],
  );
  const callsQuery = useQuery({ queryKey: ['llm-calls', queryParams], queryFn: () => listLlmCalls(queryParams) });
  const costQuery = useQuery({ queryKey: ['llm-cost-summary', filters], queryFn: () => getLlmCostSummary(filters) });
  const runQuery = useQuery({
    queryKey: ['llm-run-detail', runId],
    queryFn: () => getLlmRunDetail(runId!),
    enabled: !!runId,
  });
  const calls = callsQuery.data?.items ?? [];
  const total = callsQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const cost = costQuery.data;

  const applyFilters = () => {
    const next: LlmObservabilityFilters = {};
    for (const [key, value] of Object.entries(form)) {
      if (value.trim()) (next as Record<string, string>)[key] = value.trim();
    }
    setFilters(next);
    setPage(1);
  };
  const clearFilters = () => {
    setForm(EMPTY_FILTERS);
    setFilters({});
    setPage(1);
  };
  const download = async (kind: 'calls' | 'runs') => {
    setExportError('');
    try {
      const blob = kind === 'calls' ? await exportLlmCallsCsv(filters) : await exportLlmRunsCsv(filters);
      triggerBlobDownload(blob, kind === 'calls' ? 'llm-call-records.csv' : 'analysis-run-records.csv');
    } catch (err) {
      setExportError(extractErrorMessage(err, '导出 CSV 失败'));
    }
  };

  const renderCall = (call: LlmCallRecord) => (
    <article key={call.call_id} className="rr-panel" style={{ padding: 10 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 'var(--text-sm)' }}>
        <StatusBadge label={call.status === 'success' ? '成功' : '失败'} tone={call.status === 'success' ? 'success' : 'error'} size="small" />
        <span>{call.task_type}</span>
        <span className="mono">{call.actual_model_id ?? call.requested_model_id}</span>
        {call.agent_key && <span className="rr-muted">Agent {call.agent_key}</span>}
        <span className="rr-muted">步骤 {call.step_index ?? '—'} · 尝试 #{call.attempt_index}</span>
        <button type="button" className="rr-back-btn" style={{ marginLeft: 'auto', width: 'auto', padding: '2px 8px' }} onClick={() => setRunId(call.run_id)}>查看 run</button>
      </div>
      <div style={{ marginTop: 4, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <span>{tokens(call.usage)}</span>
        <span>耗时 {call.latency_ms ?? '—'} ms · TTFT {call.ttft_ms != null ? `${call.ttft_ms} ms (${call.ttft_source ?? '—'})` : '—'}</span>
        <span>成本 {call.total_cost != null ? `${call.currency ?? ''} ${call.total_cost}` : '未计价'}（{call.cost_source}）</span>
        {(call.retry_of_call_id || call.fallback_of_call_id) && (
          <span>
            {call.retry_of_call_id ? `重试自 ${call.retry_of_call_id.slice(0, 8)} ` : ''}
            {call.fallback_of_call_id ? `主备自 ${call.fallback_of_call_id.slice(0, 8)}` : ''}
          </span>
        )}
        {call.error_code && <span style={{ color: 'var(--state-error)' }}>{call.error_code}</span>}
        <span className="mono" title="脱敏执行快照引用">快照 {call.snapshot_ref?.snapshot_id?.slice(0, 8) ?? call.call_snapshot_id?.slice(0, 8) ?? '—'}</span>
        <span className="rr-muted">{formatDateTime(call.created_at)}</span>
      </div>
    </article>
  );

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader title="执行观测" subtitle="调用记录查询、成本按币种分桶聚合、run 追踪与 CSV 导出（仅元数据，不含密钥/Header/Prompt 正文）。" />}
      <div className="rr-panel rr-panel--lg" style={{ marginBottom: 16 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
          <FormField label="Agent key" htmlFor="obs-agent">
            <input id="obs-agent" className="knowledge-input" value={form.agent_key} onChange={(e) => setForm({ ...form, agent_key: e.target.value })} placeholder="default" />
          </FormField>
          <FormField label="模型（requested/actual）" htmlFor="obs-model">
            <input id="obs-model" className="knowledge-input mono" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} />
          </FormField>
          <FormField label="项目 ID" htmlFor="obs-project">
            <input id="obs-project" className="knowledge-input mono" value={form.project_id} onChange={(e) => setForm({ ...form, project_id: e.target.value })} />
          </FormField>
          <FormField label="task_type" htmlFor="obs-task-type">
            <select id="obs-task-type" className="knowledge-select" value={form.task_type} onChange={(e) => setForm({ ...form, task_type: e.target.value })}>
              <option value="">全部</option>
              {TASK_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </FormField>
          <FormField label="状态" htmlFor="obs-status">
            <select id="obs-status" className="knowledge-select" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
              <option value="">全部</option>
              <option value="success">success</option>
              <option value="error">error</option>
            </select>
          </FormField>
          <FormField label="开始时间（ISO）" htmlFor="obs-start">
            <input id="obs-start" className="knowledge-input mono" value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} placeholder="2026-01-01T00:00:00Z" />
          </FormField>
          <FormField label="结束时间（ISO）" htmlFor="obs-end">
            <input id="obs-end" className="knowledge-input mono" value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} placeholder="2026-12-31T23:59:59Z" />
          </FormField>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 12 }}>
          <Button variant="primary" icon={<Search size={14} />} onClick={applyFilters}>查询</Button>
          <Button variant="secondary" onClick={clearFilters}>清除筛选</Button>
          <Button variant="secondary" icon={<Download size={14} />} onClick={() => void download('calls')}>导出调用 CSV</Button>
          <Button variant="secondary" icon={<Download size={14} />} onClick={() => void download('runs')}>导出 run 汇总 CSV</Button>
          {exportError && <span style={{ color: 'var(--state-error)' }} role="alert">{exportError}</span>}
        </div>
      </div>

      <div className="rr-panel rr-panel--lg" style={{ marginBottom: 16 }} role="region" aria-label="成本聚合">
        <h2 className="rr-section-title" style={{ marginBottom: 8 }}>成本聚合（按币种分桶）</h2>
        {costQuery.isLoading ? <Skeleton rows={3} /> : costQuery.isError ? (
          <ErrorState compact title="成本聚合加载失败" onRetry={() => void costQuery.refetch()} />
        ) : cost ? (
          <>
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 'var(--text-sm)' }}>
              <span>调用 {cost.call_count}</span>
              <span>重试 {cost.retry_count}</span>
              <span>主备 {cost.fallback_count}</span>
              <span>未计价调用 {cost.unpriced_call_count}</span>
            </div>
            <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 'var(--text-sm)' }}>
              {formatCurrencyBuckets(cost.buckets).map((line) => <span key={line}>{line}</span>)}
              {formatCurrencyBuckets(cost.buckets).length === 0 && <span className="rr-muted">暂无已计价调用</span>}
            </div>
            <div style={{ marginTop: 10, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10, fontSize: 'var(--text-xs)' }}>
              {cost.by_project.map((row) => (
                <div key={row.project_id ?? 'none'} className="rr-panel" style={{ padding: 8 }}>
                  <strong>项目 {row.project_id ?? '（无项目）'}</strong>
                  <div>调用 {row.call_count} · {tokens(row.usage)}</div>
                  <div>{formatCurrencyBuckets(Object.fromEntries(Object.entries(row.cost_total).filter(([k]) => k !== 'unpriced_call_count'))).join('；') || '无已计价成本'}</div>
                </div>
              ))}
              {cost.by_agent.map((row) => (
                <div key={`${row.scope ?? 'agent'}-${row.agent_key ?? 'none'}`} className="rr-panel" style={{ padding: 8 }}>
                  <strong>{row.scope === 'system_test' ? '系统测试' : `Agent ${row.agent_key ?? '（未绑定）'}`}</strong>
                  <div>调用 {row.call_count} · {tokens(row.usage)}</div>
                  <div>{formatCurrencyBuckets(Object.fromEntries(Object.entries(row.cost_total).filter(([k]) => k !== 'unpriced_call_count'))).join('；') || '无已计价成本'}</div>
                </div>
              ))}
            </div>
          </>
        ) : null}
      </div>

      <div className="rr-panel rr-panel--lg" style={{ marginBottom: runId ? 16 : 0 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
          <h2 className="rr-section-title" style={{ margin: 0 }}>调用记录</h2>
          <span className="rr-muted">共 {total} 条</span>
        </div>
        {callsQuery.isLoading ? <Skeleton rows={5} /> : callsQuery.isError ? (
          <ErrorState title="调用记录加载失败" description="请检查筛选条件或稍后重试。" onRetry={() => void callsQuery.refetch()} />
        ) : calls.length === 0 ? (
          <EmptyState title="暂无调用记录" description="可通过筛选条件调整查询范围。" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>{calls.map(renderCall)}</div>
        )}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'flex-end', marginTop: 12 }}>
          <Button size="sm" variant="secondary" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>上一页</Button>
          <span className="rr-muted">第 {page} / {totalPages} 页</span>
          <Button size="sm" variant="secondary" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>下一页</Button>
        </div>
      </div>

      {runId && (
        <div className="rr-panel rr-panel--lg" role="region" aria-label="Run 详情">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <h2 className="rr-section-title" style={{ margin: 0 }}>Run 详情 · {runId.slice(0, 8)}</h2>
            <Button size="sm" variant="secondary" onClick={() => setRunId(null)}>关闭</Button>
          </div>
          {runQuery.isLoading ? <Skeleton rows={4} /> : runQuery.isError ? (
            <ErrorState compact title="Run 详情加载失败" onRetry={() => void runQuery.refetch()} />
          ) : runQuery.data ? (
            <>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: 'var(--text-sm)' }}>
                <StatusBadge label={runQuery.data.run.status} tone={runQuery.data.run.status === 'succeeded' ? 'success' : runQuery.data.run.status === 'failed' ? 'error' : 'info'} size="small" />
                <span>{runQuery.data.run.task_type}</span>
                <span>调用 {runQuery.data.run.call_count} · 重试 {runQuery.data.run.retry_count} · 主备 {runQuery.data.run.fallback_count}</span>
                <span>{tokens(runQuery.data.run.usage)}</span>
                {runQuery.data.run.failure_reason && <span style={{ color: 'var(--state-error)' }}>失败原因：{runQuery.data.run.failure_reason}</span>}
              </div>
              <div style={{ marginTop: 8, fontSize: 'var(--text-sm)', display: 'flex', flexDirection: 'column', gap: 4 }}>
                {formatCurrencyBuckets(Object.fromEntries(Object.entries(runQuery.data.run.cost_total).filter(([k]) => k !== 'unpriced_call_count')) as Record<string, { estimated: number; provider_reported: number }>).map((line) => <span key={line}>{line}</span>)}
                {Number(runQuery.data.run.cost_total?.unpriced_call_count ?? 0) > 0 && <span className="rr-muted">未计价调用 {Number(runQuery.data.run.cost_total.unpriced_call_count)} 次</span>}
              </div>
              <div style={{ marginTop: 10 }}>
                {runQuery.data.association_chain.map((link) => (
                  <div key={link.call_id} className="rr-list-row" style={{ fontSize: 'var(--text-xs)', gap: 8, flexWrap: 'wrap' }}>
                    <span className="mono">{link.call_id.slice(0, 8)}</span>
                    <span>#{link.attempt_index}</span>
                    <span>{link.requested_model_id}{link.actual_model_id && link.actual_model_id !== link.requested_model_id ? ` → ${link.actual_model_id}` : ''}</span>
                    {link.retry_of_call_id && <span>重试自 {link.retry_of_call_id.slice(0, 8)}</span>}
                    {link.fallback_of_call_id && <span>主备自 {link.fallback_of_call_id.slice(0, 8)} · {link.fallback_reason ?? ''}</span>}
                    <StatusBadge label={link.status} tone={link.status === 'success' ? 'success' : 'error'} size="small" />
                  </div>
                ))}
              </div>
            </>
          ) : null}
        </div>
      )}
    </div>
  );
}
