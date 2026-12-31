import { useQuery } from '@tanstack/react-query';
import { getSessionExecutionTrace, type ExecutionCallRecord, type ExecutionRunRecord } from '@/api/execution';
import Card from '@/components/ui/Card';
import StatusBadge from '@/components/ui/StatusBadge';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';

function formatDuration(ms: number | null): string {
  if (ms == null) return '—';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

function formatCostBuckets(costTotal: Record<string, unknown> | undefined): string[] {
  if (!costTotal) return [];
  const buckets: string[] = [];
  for (const [currency, value] of Object.entries(costTotal)) {
    if (currency === 'unpriced_call_count') continue;
    if (value && typeof value === 'object') {
      const entry = value as Record<string, unknown>;
      const parts: string[] = [];
      if (entry.estimated) parts.push(`估算 ${Number(entry.estimated).toFixed(6)}`);
      if (entry.provider_reported) parts.push(`供应商标报 ${Number(entry.provider_reported).toFixed(6)}`);
      buckets.push(`${currency}：${parts.join(' / ') || '0'}`);
    }
  }
  return buckets;
}

function tokenSummary(usage: Record<string, unknown> | undefined): string {
  const u = usage ?? {};
  const parts: string[] = [];
  if (u.input_tokens != null) parts.push(`输入 ${u.input_tokens}`);
  if (u.output_tokens != null) parts.push(`输出 ${u.output_tokens}`);
  if (u.cached_input_tokens != null) parts.push(`缓存 ${u.cached_input_tokens}`);
  if (u.reasoning_tokens != null) parts.push(`推理 ${u.reasoning_tokens}`);
  if (u.total_tokens != null) parts.push(`合计 ${u.total_tokens}`);
  return parts.join(' · ') || '—';
}

function CallRow({ call }: { call: ExecutionCallRecord }) {
  const linkBits: string[] = [];
  if (call.retry_of_call_id) linkBits.push(`重试自 ${call.retry_of_call_id.slice(0, 8)}`);
  if (call.fallback_of_call_id) linkBits.push(`切换自 ${call.fallback_of_call_id.slice(0, 8)}`);
  const cost = call.total_cost != null ? `${call.currency ?? ''} ${call.total_cost}` : '未计价';
  return (
    <div className="rr-list-row" style={{ alignItems: 'flex-start', gap: 10, flexWrap: 'wrap', fontSize: 'var(--text-sm)' }}>
      <div style={{ minWidth: 180 }}>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
          <StatusBadge label={call.status === 'success' ? '成功' : '失败'} tone={call.status === 'success' ? 'success' : 'error'} size="small" />
          <span className="mono rr-muted">#{call.attempt_index}</span>
          <span>{call.task_type}</span>
          {call.step_index != null && <span className="rr-muted">步骤 {call.step_index}</span>}
        </div>
        <div className="rr-muted" style={{ marginTop: 3 }}>
          {call.requested_model_id}
          {call.actual_model_id && call.actual_model_id !== call.requested_model_id ? ` → ${call.actual_model_id}` : ''}
        </div>
      </div>
      <div style={{ minWidth: 200 }}>
        <div>{tokenSummary(call.usage)}</div>
        <div className="rr-muted" style={{ marginTop: 3 }}>
          耗时 {formatDuration(call.latency_ms)} · TTFT {call.ttft_ms != null ? `${call.ttft_ms} ms (${call.ttft_source ?? '—'})` : '—'}
        </div>
      </div>
      <div style={{ minWidth: 160 }}>
        <div>成本：{cost} <span className="rr-muted">({call.cost_source})</span></div>
        <div className="rr-muted" style={{ marginTop: 3 }}>
          {call.fallback_used ? `主备切换 · ${call.fallback_reason ?? ''}` : '主模型'}
          {Object.keys(call.degraded_params ?? {}).length > 0 ? ' · 参数降级' : ''}
        </div>
      </div>
      <div style={{ minWidth: 180 }}>
        {call.error_code && <div style={{ color: 'var(--state-error)' }}>{call.error_code}{call.error_type ? ` / ${call.error_type}` : ''}</div>}
        {linkBits.length > 0 && <div className="rr-muted" style={{ marginTop: 3 }}>{linkBits.join(' · ')}</div>}
        <div className="rr-muted mono" style={{ marginTop: 3, fontSize: 'var(--text-xs)' }} title="脱敏快照引用">
          快照：{call.snapshot_ref?.snapshot_id?.slice(0, 8) ?? call.call_snapshot_id?.slice(0, 8) ?? '—'}
          {call.snapshot_ref?.model_config_hash ? ` · ${call.snapshot_ref.model_config_hash.slice(0, 8)}` : ''}
        </div>
      </div>
    </div>
  );
}

function RunBlock({ run }: { run: ExecutionRunRecord }) {
  const buckets = formatCostBuckets(run.cost_total);
  const unpriced = Number(run.cost_total?.unpriced_call_count ?? 0);
  return (
    <div className="rr-panel" style={{ padding: 12 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <StatusBadge label={run.status === 'succeeded' ? '成功' : run.status === 'running' ? '运行中' : '失败'} tone={run.status === 'succeeded' ? 'success' : run.status === 'running' ? 'accent' : 'error'} size="small" />
        <strong>{run.task_type}</strong>
        <span className="rr-muted">{run.model ?? '模型未记录'}</span>
        <span className="rr-muted">调用 {run.call_count} · 重试 {run.retry_count} · 主备 {run.fallback_count}</span>
        <span className="rr-muted">耗时 {formatDuration(run.duration_ms)}</span>
        {run.failure_reason && <span style={{ color: 'var(--state-error)' }}>失败原因：{run.failure_reason}</span>}
      </div>
      <div style={{ marginTop: 6, fontSize: 'var(--text-sm)', display: 'flex', gap: 12, flexWrap: 'wrap' }}>
        <span>Token：{tokenSummary(run.usage)}</span>
        <span>成本：{buckets.length > 0 ? buckets.join('；') : '无'}{unpriced > 0 ? `；未计价 ${unpriced} 次` : ''}</span>
        <span className="rr-muted mono" title="脱敏快照引用">Run 快照：{run.snapshot_ref?.snapshot_id?.slice(0, 8) ?? run.run_snapshot_id?.slice(0, 8) ?? '—'}</span>
        {run.agent_key && <span className="rr-muted">Agent {run.agent_key} v{run.agent_version ?? '—'}</span>}
        {run.profile_version != null && <span className="rr-muted">Profile v{run.profile_version}</span>}
      </div>
      <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 2 }}>
        {(run.calls ?? []).map((call) => <CallRow key={call.call_id} call={call} />)}
        {(run.calls ?? []).length === 0 && <span className="rr-muted">该 run 暂无调用记录</span>}
      </div>
    </div>
  );
}

/** 分析详情 run 汇总与调用追踪（只读；不展示密钥、Header 或 Prompt/Response 正文）。 */
export default function ExecutionTracePanel({ sessionId, title = '执行追踪' }: { sessionId: string; title?: string }) {
  const query = useQuery({
    queryKey: ['session-execution-runs', sessionId],
    queryFn: () => getSessionExecutionTrace(sessionId),
    enabled: !!sessionId,
    retry: false,
  });
  const runs = query.data?.runs ?? [];
  return (
    <Card
      title={title}
      extra={<span className="rr-muted">Run {query.data?.total ?? 0}</span>}
    >
      {query.isLoading ? <Skeleton rows={4} /> : query.isError ? (
        <ErrorState compact title="执行追踪加载失败" onRetry={() => void query.refetch()} />
      ) : runs.length === 0 ? (
        <EmptyState compact title="暂无执行记录" description="该会话尚无统一执行层的 run 记录（可能为迁移前旧会话）。" />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {runs.map((run) => <RunBlock key={run.run_id} run={run} />)}
        </div>
      )}
    </Card>
  );
}
