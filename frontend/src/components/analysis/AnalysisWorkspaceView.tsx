import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  cancelAnalysisSession,
  createArtifactRevision,
  finalizeAnalysisSession,
  getSessionEvidence,
  listAnalysisMessages,
  listAnalysisRuns,
  listArtifactRevisions,
  sendAnalysisMessage,
  type AnalysisSession,
  type Artifact,
} from '@/api/analysis';
import { useAnalysisStream } from '@/hooks/useAnalysisStream';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import AnalysisMessageStream from '@/components/analysis/AnalysisMessageCards';
import ArtifactWorkspace from '@/components/analysis/ArtifactWorkspace';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';

export default function AnalysisWorkspaceView({ session, initialView = 'artifact' }: { session: AnalysisSession; initialView?: string }) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const perm = getProjectCapabilities(user, session.project_id);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(session.artifacts?.[0]?.id ?? null);
  const [selectedRevisionId, setSelectedRevisionId] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [view, setView] = useState(initialView === 'execution' ? 'execution' : 'artifact');
  const [finalizing, setFinalizing] = useState(false);

  const readonly = session.status === 'FINALIZING';
  const sessionId = session.session_id;
  const messagesQuery = useQuery({ queryKey: ['analysis-messages', sessionId], queryFn: () => listAnalysisMessages(sessionId), retry: false });
  const stream = useAnalysisStream(sessionId, { enabled: !readonly, initialMessages: messagesQuery.data?.messages });
  const runsQuery = useQuery({ queryKey: ['analysis-runs', sessionId], queryFn: () => listAnalysisRuns(sessionId), retry: false });
  const evidenceQuery = useQuery({ queryKey: ['analysis-evidence', sessionId], queryFn: () => getSessionEvidence(sessionId), retry: false });

  const artifacts = session.artifacts ?? [];
  const selectedArtifact: Artifact | null = artifacts.find((a) => a.id === selectedArtifactId) ?? artifacts[0] ?? null;
  const revisionsQuery = useQuery({
    queryKey: ['artifact-revisions', selectedArtifact?.id],
    queryFn: () => listArtifactRevisions(selectedArtifact!.id),
    enabled: !!selectedArtifact?.id,
    retry: false,
  });
  const revisions = useMemo(() => {
    const items = revisionsQuery.data?.revisions ?? [];
    if (items.length) return items;
    return selectedArtifact?.current_revision ? [selectedArtifact.current_revision] : [];
  }, [revisionsQuery.data, selectedArtifact]);

  useEffect(() => {
    if (session.artifacts?.length && !selectedArtifactId) setSelectedArtifactId(session.artifacts[0].id);
  }, [session.artifacts, selectedArtifactId]);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['analysis-session', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-messages', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-runs', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['artifact-revisions'] });
  };

  const submitMessage = async () => {
    if (!input.trim() || sending || readonly) return;
    setSending(true);
    setError('');
    try {
      const key = `${sessionId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await sendAnalysisMessage(sessionId, input.trim(), key);
      const newMsgs = [res.message, res.assistant_message].filter(Boolean) as typeof stream.messages;
      if (newMsgs.length) {
        stream.setMessages((prev) => {
          const map = new Map(prev.map((m) => [m.sequence, m]));
          for (const m of newMsgs) map.set(m.sequence, m);
          return Array.from(map.values()).sort((a, b) => a.sequence - b.sequence);
        });
      }
      setInput('');
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : '发送失败');
    } finally { setSending(false); }
  };

  const handleFinalize = async () => {
    if (finalizing) return;
    setFinalizing(true);
    setError('');
    try {
      await finalizeAnalysisSession(sessionId, `finalize-${sessionId}`);
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : '触发完成失败');
    } finally { setFinalizing(false); }
  };

  const handleCancel = async () => {
    try { await cancelAnalysisSession(sessionId); refresh(); } catch (err) { setError(err instanceof Error ? err.message : '取消失败'); }
  };

  const handleEdit = async (content: string) => {
    if (!selectedArtifact) return;
    try {
      await createArtifactRevision(selectedArtifact.id, {
        content,
        expected_parent_revision_id: revisions[revisions.length - 1]?.id,
      });
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存 Revision 失败');
    }
  };

  const snapshot = session.input_snapshot ?? ((session.config as Record<string, unknown> | undefined)?.input_snapshot as Record<string, unknown> | undefined) ?? {};

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }} data-testid="analysis-workspace">
      <div className="rr-panel" style={{ padding: 12, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{session.title || '分析会话'}</strong>
        <StatusBadge label={session.status} tone={session.status === 'NEEDS_ATTENTION' ? 'warning' : 'info'} size="small" />
        <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>项目：{session.project_id.slice(0, 8)}</span>
        {session.source_session_id && <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>来源 Session：{session.source_session_id.slice(0, 8)}</span>}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
          <Button size="sm" variant="secondary" onClick={() => setView(view === 'execution' ? 'artifact' : 'execution')}>{view === 'execution' ? '返回产物' : '执行记录'}</Button>
          {!readonly && <Button size="sm" variant="secondary" onClick={() => void handleCancel()}>取消</Button>}
          <Button size="sm" variant="primary" disabled={readonly || finalizing} onClick={() => void handleFinalize()}>{finalizing ? '固化中…' : '完成分析'}</Button>
        </div>
      </div>
      {error && <div className="rr-banner error" role="alert">{error}</div>}
      {session.finalization?.stages?.length ? (
        <div className="rr-panel" style={{ padding: 10 }} data-testid="finalization-progress">
          <strong style={{ fontSize: 'var(--text-sm)' }}>完成进度：{session.finalization.status}</strong>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
            {session.finalization.stages.map((st) => (
              <span key={st.stage} className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{st.stage}: {st.status}</span>
            ))}
          </div>
        </div>
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: `${leftCollapsed ? '48px' : '230px'} minmax(0, 1fr) ${rightCollapsed ? '48px' : '340px'}`, gap: 12, alignItems: 'start' }}>
        <aside className="rr-panel" style={{ padding: leftCollapsed ? 6 : 12 }} aria-label="左侧导航">
          <button type="button" className="rr-btn rr-btn--ghost" onClick={() => setLeftCollapsed((v) => !v)} aria-label={leftCollapsed ? '展开左栏' : '收起左栏'}>{leftCollapsed ? '»' : '« 收起'}</button>
          {!leftCollapsed && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
              <div>
                <div className="rr-field-label">输入来源摘要</div>
                <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>深度：{String(snapshot.depth ?? 'standard')}</div>
                <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>重点：{String(snapshot.analysis_focus || '—')}</div>
                <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>来源输入：{Array.isArray(snapshot.requirement_inputs) ? snapshot.requirement_inputs.length : 0} 条</div>
              </div>
              <div>
                <div className="rr-field-label">产物列表</div>
                {artifacts.length === 0 && <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>暂无产物</div>}
                {artifacts.map((a) => (
                  <button key={a.id} type="button" className={`rr-btn ${selectedArtifact?.id === a.id ? 'rr-btn--primary' : 'rr-btn--secondary'}`} style={{ display: 'block', width: '100%', marginBottom: 4 }} onClick={() => { setSelectedArtifactId(a.id); setSelectedRevisionId(null); setView('artifact'); }}>
                    {a.artifact_type} · {a.status}
                  </button>
                ))}
              </div>
              <div>
                <div className="rr-field-label">Revision 历史</div>
                {revisions.map((r) => (
                  <button key={r.id} type="button" className="rr-btn rr-btn--ghost" style={{ display: 'block', fontSize: 'var(--text-xs)' }} onClick={() => { setSelectedRevisionId(r.id); setView('artifact'); }}>
                    v{r.revision_no} · {r.quality_status ?? 'PENDING'}
                  </button>
                ))}
              </div>
              <div>
                <div className="rr-field-label">Evidence（{evidenceQuery.data?.items?.length ?? 0}）</div>
                {(evidenceQuery.data?.items ?? []).slice(0, 8).map((ev, i) => (
                  <div key={ev.evidence_id || i} className="mono" style={{ fontSize: 'var(--text-xs)' }}>{ev.evidence_id || ev.id}</div>
                ))}
              </div>
              <div>
                <div className="rr-field-label">执行记录 / Run</div>
                {(runsQuery.data?.runs ?? []).map((r) => (
                  <div key={r.id} className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{r.run_type} · {r.status}</div>
                ))}
                {(runsQuery.data?.runs ?? []).map((r) => (
                  <div key={`${r.id}-detail`} className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>轮数 {r.rounds_used ?? 0} · 工具 {r.tool_calls_used ?? 0}</div>
                ))}
              </div>
            </div>
          )}
        </aside>

        <main style={{ minWidth: 0 }}>
          {view === 'execution' ? (
            <div className="rr-panel" style={{ padding: 16 }} data-testid="execution-records">
              <h3 className="rr-card-title">执行记录与检查点视图</h3>
              {(runsQuery.data?.runs ?? []).length === 0 && <div className="rr-muted">暂无 Run 记录。</div>}
              {(runsQuery.data?.runs ?? []).map((r) => (
                <div key={r.id} className="rr-list-row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <strong>{r.run_type}</strong>
                  <StatusBadge label={r.status} tone={r.status === 'SUCCESS' ? 'success' : r.status === 'FAILED' ? 'error' : 'info'} size="small" />
                  <span className="rr-muted">轮数 {r.rounds_used ?? 0} / 工具 {r.tool_calls_used ?? 0}</span>
                  {r.termination_reason && <span className="rr-muted">终止原因 {r.termination_reason}</span>}
                </div>
              ))}
            </div>
          ) : (
            <ArtifactWorkspace
              artifact={selectedArtifact}
              revisions={revisions}
              selectedRevisionId={selectedRevisionId}
              onSelectRevision={setSelectedRevisionId}
              evidence={evidenceQuery.data?.items ?? []}
              canWrite={perm.canWrite && !readonly}
              canOverride={perm.canReview && !readonly}
              onEdit={handleEdit}
            />
          )}
        </main>

        <aside className="rr-panel" style={{ padding: rightCollapsed ? 6 : 12 }} aria-label="对话区">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            {!rightCollapsed && <strong style={{ fontSize: 'var(--text-sm)' }}>对话 · <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{stream.connected ? '实时连接' : stream.reconnecting ? '重连中…' : '未连接'}</span></strong>}
            <button type="button" className="rr-btn rr-btn--ghost" onClick={() => setRightCollapsed((v) => !v)} aria-label={rightCollapsed ? '展开对话' : '收缩对话'}>{rightCollapsed ? '«' : '» 收缩'}</button>
          </div>
          {!rightCollapsed && (
            <>
              {stream.error && <div className="rr-banner error" style={{ marginBottom: 8 }}>{stream.error}</div>}
              <div style={{ maxHeight: 480, overflow: 'auto', marginBottom: 8 }}>
                <AnalysisMessageStream messages={stream.messages} />
              </div>
              {!readonly ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <textarea aria-label="发送消息" className="knowledge-input" placeholder="输入问题、补充信息或操作请求…" value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void submitMessage(); } }} />
                  <Button size="sm" variant="primary" loading={sending} onClick={() => void submitMessage()}>发送</Button>
                </div>
              ) : (
                <div className="rr-banner">Session 正在固化，写入入口已关闭。</div>
              )}
            </>
          )}
        </aside>
      </div>
      <div style={{ fontSize: 'var(--text-xs)' }} className="rr-muted">
        <Link to={`/analysis?projectId=${session.project_id}`}>返回分析列表</Link>
      </div>
    </div>
  );
}
