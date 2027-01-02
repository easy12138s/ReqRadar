import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Clock, Square, Wrench } from 'lucide-react';
import type { ExecutionSummary, Run } from '@/api/analysis';
import { runStatusMeta, runTypeLabel, terminationReasonLabel } from '@/constants/analysisLabels';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';
import { formatTimeAgo } from '@/utils/format';

const CHECKPOINT_STAGE_LABELS: Record<string, string> = {
  result_saved: '分析结果已落库',
  loop: '工具推理循环',
  waiting_user: '等待用户补充',
  report: '报告生成阶段',
};

export function formatCost(costTotal: ExecutionSummary['usage']['cost_total'] | undefined): string {
  if (!costTotal) return '—';
  const parts: string[] = [];
  for (const [currency, val] of Object.entries(costTotal)) {
    if (currency === 'unpriced_call_count' || val == null || typeof val !== 'object') continue;
    const amount = Number(val.provider_reported ?? 0) > 0 ? Number(val.provider_reported) : Number(val.estimated ?? 0);
    const symbol = currency.toUpperCase() === 'CNY' || currency.toUpperCase() === 'RMB' ? '¥ ' : `${currency} `;
    parts.push(`${symbol}${amount.toFixed(4)}`);
  }
  return parts.length ? parts.join(' / ') : '—';
}

function durationLabel(start?: string, end?: string | null): string | null {
  if (!start || !end) return null;
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (Number.isNaN(ms) || ms < 0) return null;
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export default function ExecutionDetailPanel({
  summary,
  fallbackRuns,
  loading = false,
  canWrite = false,
  onCancelRun,
}: {
  summary?: ExecutionSummary;
  fallbackRuns: Run[];
  loading?: boolean;
  canWrite?: boolean;
  onCancelRun?: (runId: string) => Promise<void>;
}) {
  const runs = summary?.runs ?? fallbackRuns;
  const [expandedRun, setExpandedRun] = useState<string | null>(null);
  const [showRaw, setShowRaw] = useState<Record<string, boolean>>({});
  const [cancelingId, setCancelingId] = useState<string | null>(null);

  const usage = summary?.usage;
  const maxRounds = (r: Run) => Number(r.budget?.max_rounds ?? 0) || 20;

  return (
    <div className="ws-doc-scroll" data-testid="execution-records">
      <div style={{ maxWidth: 960, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="ws-card-panel" style={{ padding: '14px 16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
            <strong style={{ fontSize: 15 }}>执行记录与检查点视图</strong>
            <span className="rr-muted" style={{ fontSize: 12 }}>{loading ? '加载中…' : `共 ${runs.length} 次 Run`}</span>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 10 }}>
            <div>
              <div style={{ fontSize: 12, color: '#71717A' }}>Token 用量（输入/输出）</div>
              <div style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>
                {usage?.recorded ? `${usage.input_tokens.toLocaleString()} / ${usage.output_tokens.toLocaleString()}` : '—'}
              </div>
            </div>
            <div>
              <div style={{ fontSize: 12, color: '#71717A' }}>总 Token</div>
              <div style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>{usage?.recorded ? usage.total_tokens.toLocaleString() : '—'}</div>
            </div>
            <div>
              <div style={{ fontSize: 12, color: '#71717A' }}>估算/实报成本</div>
              <div style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>{usage?.recorded ? formatCost(usage.cost_total) : '—'}</div>
            </div>
            <div>
              <div style={{ fontSize: 12, color: '#71717A' }}>模型调用次数</div>
              <div style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>{usage ? `${usage.call_count} 次` : '—'}</div>
            </div>
          </div>
          {usage && !usage.recorded && (
            <div className="rr-muted" style={{ fontSize: 12, marginTop: 8 }}>该会话暂无模型计量记录（历史测试桩或外部未落库调用不做估算）。</div>
          )}
        </div>

        {runs.length === 0 && (
          <div className="ws-card-panel" style={{ textAlign: 'center', color: 'var(--color-text-secondary)', padding: 32 }}>
            尚未执行任何分析 Run。可通过右上角「运行分析」或对话指令发起。
          </div>
        )}

        {runs.map((r) => {
          const meta = runStatusMeta(r.status);
          const open = expandedRun === r.id;
          const tools = (summary?.tools ?? []).filter((t) => t.run_id === r.id);
          const cps = (summary?.checkpoints ?? []).filter((c) => c.run_id === r.id);
          const budgetRounds = maxRounds(r);
          const pct = Math.min(100, Math.round(((r.rounds_used ?? 0) / Math.max(1, budgetRounds)) * 100));
          const dur = durationLabel(r.started_at || r.created_at, r.finished_at);
          return (
            <div key={r.id} className="ws-card-panel" style={{ padding: 0, overflow: 'hidden' }}>
              <div style={{ padding: '12px 14px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <button type="button" className="ws-icon-btn" aria-label={`${open ? '收起' : '展开'} Run 详情`} onClick={() => setExpandedRun(open ? null : r.id)}>
                    {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                  </button>
                  <strong style={{ fontSize: 14 }}>{runTypeLabel(r.run_type)}</strong>
                  <StatusBadge label={meta.label} tone={meta.tone} dot={r.status === 'RUNNING'} size="small" />
                  <span className="rr-muted" style={{ fontSize: 12 }}>轮次 {r.rounds_used ?? 0}/{budgetRounds} · 工具调用 {r.tool_calls_used ?? 0} 次</span>
                  {dur && <span className="rr-muted" style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 3 }}><Clock size={11} /> {dur}</span>}
                  <span className="rr-muted" style={{ fontSize: 12, marginLeft: 'auto' }} title={r.created_at}>{r.created_at ? formatTimeAgo(r.created_at) : ''}</span>
                  {canWrite && onCancelRun && (r.status === 'PENDING' || r.status === 'RUNNING' || r.status === 'WAITING_USER') && (
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<Square size={11} />}
                      loading={cancelingId === r.id}
                      onClick={() => {
                        setCancelingId(r.id);
                        void onCancelRun(r.id).finally(() => setCancelingId(null));
                      }}
                    >
                      停止本次运行
                    </Button>
                  )}
                </div>
                <div style={{ marginTop: 8, height: 4, borderRadius: 4, background: '#F3F4F6', overflow: 'hidden' }} title={`预算轮次进度 ${pct}%`}>
                  <div style={{ width: `${r.status === 'SUCCESS' ? 100 : Math.max(pct, r.rounds_used ? 6 : 0)}%`, height: '100%', background: r.status === 'FAILED' ? 'var(--state-error)' : 'var(--rr-accent)', transition: 'width .3s ease' }} />
                </div>
                {(r.error_message || r.termination_reason) && (
                  <div style={{ marginTop: 8, fontSize: 12, color: r.status === 'FAILED' ? 'var(--state-error)' : 'var(--color-text-secondary)' }}>
                    {r.termination_reason ? `终止原因：${terminationReasonLabel(r.termination_reason)}` : ''}{r.error_message ? ` · ${r.error_message.slice(0, 160)}` : ''}
                  </div>
                )}
              </div>

              {open && (
                <div style={{ borderTop: '1px solid var(--color-divider)', padding: '10px 14px 12px', background: '#FCFCFD' }}>
                  <div className="ws-section-label" style={{ paddingTop: 2 }}>工具调用明细（{tools.length}）</div>
                  {tools.length === 0 ? (
                    <div className="rr-muted" style={{ fontSize: 12 }}>本次 Run 暂无工具调用记录。</div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {tools.map((t) => (
                        <div key={t.id} className="ws-tool-card">
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '7px 10px', flexWrap: 'wrap' }}>
                            <Wrench size={12} style={{ color: '#71717A' }} />
                            <strong className="mono" style={{ fontSize: 12 }}>{t.tool_name}</strong>
                            <StatusBadge label={t.tool_tier === 'Mutation' || t.tool_tier === 'Write' ? '写入' : '只读'} tone={t.tool_tier === 'Mutation' ? 'warning' : 'neutral'} size="small" />
                            <StatusBadge label={t.status === 'success' || t.status === 'ok' ? '成功' : '失败'} tone={t.status === 'success' || t.status === 'ok' ? 'success' : 'error'} size="small" />
                            <span className="rr-muted" style={{ marginLeft: 'auto', fontSize: 11 }}>{t.duration_ms ? `${t.duration_ms} ms` : ''}</span>
                          </div>
                          {(t.summary || t.error) && (
                            <div style={{ padding: '0 10px 7px', fontSize: 12, color: '#3F3F46' }}>{t.error || t.summary}</div>
                          )}
                          {t.arguments && Object.keys(t.arguments).length > 0 && (
                            <details style={{ padding: '0 10px 7px' }}>
                              <summary style={{ fontSize: 11, color: '#71717A', cursor: 'pointer' }}>查看调用参数</summary>
                              <pre className="rr-code-block" style={{ fontSize: 11, maxHeight: 160, overflow: 'auto', marginTop: 6 }}>{JSON.stringify(t.arguments, null, 2)}</pre>
                            </details>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="ws-section-label">检查点（{cps.length}）</div>
                  {cps.length === 0 ? (
                    <div className="rr-muted" style={{ fontSize: 12 }}>暂无 Checkpoint 记录。</div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {cps.map((cp) => (
                        <div key={cp.id} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, padding: '5px 8px', background: '#fff', border: '1px solid var(--color-divider)', borderRadius: 6, flexWrap: 'wrap' }}>
                          <span className="ws-tag">v{cp.version}</span>
                          <span>{CHECKPOINT_STAGE_LABELS[cp.stage] ?? cp.stage}</span>
                          <span className="rr-muted">轮次 {cp.summary?.rounds ?? '—'} · 工具 {cp.summary?.tool_calls ?? '—'}</span>
                          {cp.summary?.last_summary && (
                            <button
                              type="button"
                              className="ws-pill-btn"
                              style={{ height: 20, fontSize: 11, marginLeft: 'auto' }}
                              onClick={() => setShowRaw((s) => ({ ...s, [cp.id]: !s[cp.id] }))}
                            >
                              {showRaw[cp.id] ? '收起摘要' : '查看摘要'}
                            </button>
                          )}
                          {showRaw[cp.id] && cp.summary?.last_summary && <div style={{ flexBasis: '100%', color: '#52525B' }}>{cp.summary.last_summary}</div>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** 供列表/左栏复用的最新 Run 摘要计算 */
export function useLatestRunMap(_runs: Run[]) {
  return useMemo(() => new Map(_runs.map((r) => [r.id, r])), [_runs]);
}
