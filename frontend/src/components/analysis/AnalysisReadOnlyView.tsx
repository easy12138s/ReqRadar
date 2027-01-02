import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Circle, XCircle } from 'lucide-react';
import {
  getSessionEvidence,
  getSessionExecutionSummary,
  listAnalysisRuns,
  listArtifactRevisions,
  listNominations,
  type AnalysisSession,
} from '@/api/analysis';
import { listProjects } from '@/api/projects';
import {
  DEPTH_LABELS,
  FINALIZATION_STAGE_LABELS,
  nominationStatusMeta,
  qualityStatusMeta,
  runStatusMeta,
  runTypeLabel,
  sessionLifecycleMeta,
  sessionTitleText,
} from '@/constants/analysisLabels';
import ArtifactWorkspace from '@/components/analysis/ArtifactWorkspace';
import { formatCost } from '@/components/analysis/ExecutionDetailPanel';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';

export default function AnalysisReadOnlyView({ session }: { session: AnalysisSession }) {
  const artifacts = session.artifacts ?? [];
  const defaultArtifact = artifacts.find((a) => a.artifact_type === 'REPORT') ?? artifacts[0] ?? null;
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(defaultArtifact?.id ?? null);
  const [selectedRevisionId, setSelectedRevisionId] = useState<string | null>(null);
  const artifact = artifacts.find((a) => a.id === selectedArtifactId) ?? artifacts[0] ?? null;

  const revisionsQuery = useQuery({
    queryKey: ['artifact-revisions', artifact?.id],
    queryFn: () => listArtifactRevisions(artifact!.id),
    enabled: !!artifact?.id,
    retry: false,
  });
  const revisions = useMemo(() => {
    const list = revisionsQuery.data?.revisions ?? [];
    if (list.length) return list;
    return artifact?.current_revision ? [artifact.current_revision] : [];
  }, [revisionsQuery.data, artifact]);
  const currentSelected = revisions.find((r) => r.id === selectedRevisionId) ?? revisions[revisions.length - 1] ?? artifact?.current_revision ?? null;

  const evidenceQuery = useQuery({ queryKey: ['analysis-evidence', session.session_id], queryFn: () => getSessionEvidence(session.session_id), retry: false });
  const runsQuery = useQuery({ queryKey: ['analysis-runs', session.session_id], queryFn: () => listAnalysisRuns(session.session_id), retry: false });
  const execSummaryQuery = useQuery({ queryKey: ['analysis-execution-summary', session.session_id], queryFn: () => getSessionExecutionSummary(session.session_id), retry: false });
  const nominationsQuery = useQuery({ queryKey: ['analysis-nominations', session.project_id], queryFn: () => listNominations(session.project_id), retry: false });
  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), staleTime: 60_000, retry: false });

  const evidence = useMemo(() => evidenceQuery.data?.items ?? [], [evidenceQuery.data]);
  const runs = runsQuery.data?.runs ?? session.runs ?? [];
  const nominations = nominationsQuery.data?.items ?? [];
  const usage = execSummaryQuery.data?.usage;
  const lifecycle = sessionLifecycleMeta(session.status);
  const title = sessionTitleText(session);
  const projectName = projectsQuery.data?.items?.find((p) => p.id === session.project_id)?.name ?? `项目 ${session.project_id.slice(0, 8)}`;

  const source = `/analysis/new?projectId=${session.project_id}&sourceSessionId=${session.session_id}${currentSelected ? `&sourceArtifactRevisionId=${currentSelected.id}` : ''}`;
  const snapshot = session.input_snapshot ?? ((session.config as Record<string, unknown> | undefined)?.input_snapshot as Record<string, unknown> | undefined) ?? {};

  const qMeta = qualityStatusMeta(currentSelected?.quality_status);
  const fin = session.finalization;
  const finSucceededCount = (fin?.stages ?? []).filter((s) => s.status === 'SUCCEEDED').length;
  const hasArtifact = Boolean(artifact && currentSelected);

  return (
    <div className="ws-readonly" data-testid="analysis-readonly">
      <header className="ws-topbar">
        <Link to={`/analysis?projectId=${session.project_id}`} className="ws-icon-btn ws-icon-btn--bordered" aria-label="返回分析中心" title="返回分析中心">
          <ArrowLeft size={16} />
        </Link>
        <h1 className="ws-topbar-title" title={title}>{title}</h1>
        <StatusBadge label={lifecycle.label} tone={lifecycle.tone} />
        {!hasArtifact && <StatusBadge label="无正式产物" tone="warning" size="small" />}
        <span className="ws-tag" style={{ background: '#F4F4F5', color: '#52525B', borderColor: '#E4E4E7' }}>只读归档</span>
        <Link to={`/projects/${session.project_id}`} className="rr-muted" style={{ fontSize: 12 }}>{projectName}</Link>
        <div style={{ marginLeft: 'auto' }}>
          {hasArtifact ? (
            <Link to={source}><Button variant="primary">基于此报告新建分析</Button></Link>
          ) : (
            <Link to={`/analysis/new?projectId=${session.project_id}`}><Button variant="secondary">新建分析</Button></Link>
          )}
        </div>
      </header>

      <div className="ws-readonly-scroll">
        <div style={{ maxWidth: 1440, margin: '0 auto' }}>
          <div className={hasArtifact ? 'rr-muted' : 'rr-banner warning'} style={{ fontSize: 12 }}>
            {!hasArtifact
              ? '该会话未生成 Report / Plan 正式产物，没有可冻结的报告；可查看历史记录或新建分析重新运行。'
              : session.status === 'CANCELLED'
                ? '会话已取消，历史记录仅供查阅。'
                : `分析结果已冻结，原报告不会因子会话新建分析而修改 · 完成于 ${session.updated_at ? new Date(session.updated_at).toLocaleString('zh-CN') : '—'}`}
          </div>

          <div className="ws-metric-band" aria-label="Token 与成本用量">
            <div className="ws-metric-box">
              <div style={{ fontSize: 12, color: '#71717A' }}>报告版本与质量</div>
              <div className="ws-metric-num">{currentSelected ? `v${currentSelected.revision_no}` : '无产物'} <span style={{ fontSize: 12, fontWeight: 500, color: qMeta.tone === 'success' ? 'var(--state-success)' : '#71717A' }}>{currentSelected ? qMeta.label : ''}</span></div>
            </div>
            <div className="ws-metric-box">
              <div style={{ fontSize: 12, color: '#71717A' }}>模型 Token 用量</div>
              <div className="ws-metric-num">{usage?.recorded ? usage.total_tokens.toLocaleString() : '—'}</div>
              <div style={{ fontSize: 11, color: '#A1A1AA', marginTop: 2 }}>
                {usage?.recorded ? `输入 ${usage.input_tokens.toLocaleString()} · 输出 ${usage.output_tokens.toLocaleString()}` : '暂无模型计量记录'}
              </div>
            </div>
            <div className="ws-metric-box">
              <div style={{ fontSize: 12, color: '#71717A' }}>估算成本</div>
              <div className="ws-metric-num">{usage?.recorded ? formatCost(usage.cost_total) : '—'}</div>
              <div style={{ fontSize: 11, color: '#A1A1AA', marginTop: 2 }}>{usage?.recorded ? `共 ${usage.call_count} 次模型调用` : '未产生已记录调用'}</div>
            </div>
            <div className="ws-metric-box">
              <div style={{ fontSize: 12, color: '#71717A' }}>证据引用 / 知识提名</div>
              <div className="ws-metric-num">{evidence.length} 条 / {nominations.length} 条</div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 292px', gap: 12, alignItems: 'start' }}>
            <div style={{ border: '1px solid var(--color-border)', borderRadius: 10, background: '#fff', overflow: 'hidden', minHeight: 480, display: 'flex', flexDirection: 'column' }}>
              {artifacts.length > 1 && (
                <div style={{ display: 'flex', gap: 6, padding: '8px 12px', background: '#FAFAFA', borderBottom: '1px solid var(--color-divider)' }}>
                  {artifacts.map((a) => (
                    <Button key={a.id} size="sm" variant={a.id === artifact?.id ? 'primary' : 'ghost'} onClick={() => { setSelectedArtifactId(a.id); setSelectedRevisionId(null); }}>
                      {a.artifact_type === 'PLAN' ? 'Plan 方案' : 'Report 报告'}
                    </Button>
                  ))}
                </div>
              )}
              {artifact ? (
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  <ArtifactWorkspace
                    artifact={artifact}
                    revisions={revisions}
                    selectedRevisionId={selectedRevisionId}
                    onSelectRevision={setSelectedRevisionId}
                    evidence={evidence}
                    canWrite={false}
                    canOverride={false}
                  />
                </div>
              ) : (
                <div style={{ padding: 40, textAlign: 'center', color: '#71717A' }}>该会话未生成 Report / Plan 正式产物。</div>
              )}
            </div>

            <aside style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="ws-card-panel" style={{ padding: '11px 12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                  <strong style={{ fontSize: 13 }}>完成流程</strong>
                  <span className="rr-muted" style={{ fontSize: 11 }}>{fin ? `${finSucceededCount}/${fin.stages?.length ?? 0} 成功` : '未触发'}</span>
                </div>
                {fin?.stages?.length ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {fin.stages.map((st) => (
                      <div key={st.stage} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                        {st.status === 'SUCCEEDED'
                          ? <CheckCircle2 size={13} style={{ color: 'var(--state-success)' }} />
                          : st.status === 'FAILED'
                            ? <XCircle size={13} style={{ color: 'var(--state-error)' }} />
                            : <Circle size={13} style={{ color: '#A1A1AA' }} />}
                        <span style={{ flex: 1 }}>{FINALIZATION_STAGE_LABELS[st.stage] ?? st.stage}</span>
                        <span className="rr-muted" style={{ fontSize: 11 }}>{st.status === 'SUCCEEDED' ? '成功' : st.status === 'FAILED' ? '失败' : st.status}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="rr-muted" style={{ fontSize: 12 }}>{session.status === 'CANCELLED' ? '会话已取消，无固化流程。' : '暂无 Finalization 阶段记录。'}</div>
                )}
              </div>

              <div className="ws-card-panel" style={{ padding: '11px 12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                  <strong style={{ fontSize: 13 }}>知识提名</strong>
                  <span className="rr-muted" style={{ fontSize: 11 }}>{nominations.length}</span>
                </div>
                {nominationsQuery.isError ? (
                  <div style={{ fontSize: 12, color: 'var(--state-error)' }}>
                    知识提名加载失败。
                    <Button size="sm" variant="text" onClick={() => void nominationsQuery.refetch()}>重试</Button>
                  </div>
                ) : nominations.length === 0 ? (
                  <div className="rr-muted" style={{ fontSize: 12 }}>暂无知识提名记录。</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {nominations.slice(0, 6).map((n) => {
                      const nm = nominationStatusMeta(n.status);
                      return (
                        <div key={n.id} style={{ borderBottom: '1px solid #F4F4F5', paddingBottom: 7 }}>
                          <div style={{ fontSize: 12, fontWeight: 500, lineHeight: 1.4, marginBottom: 4, wordBreak: 'break-all' }}>{n.title}</div>
                          <StatusBadge label={nm.label} tone={nm.tone} size="small" />
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="ws-card-panel" style={{ padding: '11px 12px' }}>
                <strong style={{ fontSize: 13, display: 'block', marginBottom: 6 }}>输入与执行摘要</strong>
                <div style={{ fontSize: 12, color: '#52525B', lineHeight: 1.7 }}>
                  <div>分析深度：{DEPTH_LABELS[String(snapshot.depth || 'standard')] || String(snapshot.depth)}</div>
                  <div>来源输入：{Array.isArray(snapshot.requirement_inputs) ? snapshot.requirement_inputs.length : 0} 项</div>
                </div>
                <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 5 }}>
                  {runs.slice(0, 5).map((r) => {
                    const rm = runStatusMeta(r.status);
                    return (
                      <div key={r.id} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 12 }}>
                        <span>{runTypeLabel(r.run_type)}</span>
                        <StatusBadge label={rm.label} tone={rm.tone} size="small" />
                      </div>
                    );
                  })}
                  {runs.length === 0 && <div className="rr-muted" style={{ fontSize: 12 }}>无执行 Run。</div>}
                </div>
              </div>
            </aside>
          </div>
        </div>
      </div>
    </div>
  );
}
