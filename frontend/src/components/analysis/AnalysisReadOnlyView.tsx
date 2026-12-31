import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  getSessionEvidence,
  listAnalysisRuns,
  listArtifactRevisions,
  listNominations,
  type AnalysisSession,
} from '@/api/analysis';
import ArtifactWorkspace from '@/components/analysis/ArtifactWorkspace';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';

export default function AnalysisReadOnlyView({ session }: { session: AnalysisSession }) {
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(session.artifacts?.[0]?.id ?? null);
  const artifacts = session.artifacts ?? [];
  const artifact = artifacts.find((a) => a.id === selectedArtifactId) ?? artifacts[0] ?? null;
  const revisionsQuery = useQuery({
    queryKey: ['artifact-revisions', artifact?.id],
    queryFn: () => listArtifactRevisions(artifact!.id),
    enabled: !!artifact?.id,
    retry: false,
  });
  const revisions = revisionsQuery.data?.revisions ?? (artifact?.current_revision ? [artifact.current_revision] : []);
  const evidenceQuery = useQuery({ queryKey: ['analysis-evidence', session.session_id], queryFn: () => getSessionEvidence(session.session_id), retry: false });
  const runsQuery = useQuery({ queryKey: ['analysis-runs', session.session_id], queryFn: () => listAnalysisRuns(session.session_id), retry: false });
  const nominationsQuery = useQuery({ queryKey: ['analysis-nominations', session.project_id], queryFn: () => listNominations(session.project_id), retry: false });
  const latestRevisionId = revisions[revisions.length - 1]?.id ?? artifact?.current_revision_id ?? '';
  const source = `/analysis/new?projectId=${session.project_id}&sourceSessionId=${session.session_id}${latestRevisionId ? `&sourceArtifactRevisionId=${latestRevisionId}` : ''}`;
  const snapshot = session.input_snapshot ?? ((session.config as Record<string, unknown> | undefined)?.input_snapshot as Record<string, unknown> | undefined) ?? {};

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }} data-testid="analysis-readonly">
      <div className="rr-panel" style={{ padding: 16, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <div>
          <h2 style={{ margin: 0 }}>{session.title || '已完成分析'}</h2>
          <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>只读结果页 · 分析完成后历史产物与对话不可修改</div>
        </div>
        <StatusBadge label={session.status} tone="success" size="small" />
        <div style={{ marginLeft: 'auto' }}>
          <Link to={source}><Button variant="primary">新建分析</Button></Link>
        </div>
      </div>

      <div className="rr-panel" style={{ padding: 12 }} data-testid="readonly-input-summary">
        <div className="rr-field-label">输入来源摘要</div>
        <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>
          深度：{String(snapshot.depth ?? 'standard')} · 分析重点：{String(snapshot.analysis_focus || '—')} · 来源输入：{Array.isArray(snapshot.requirement_inputs) ? snapshot.requirement_inputs.length : 0} 条
          {session.source_session_id ? ` · 来源 Session：${session.source_session_id.slice(0, 8)}` : ''}
        </div>
      </div>

      <div className="rr-panel" style={{ padding: 12, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <strong>产物：</strong>
        {artifacts.length === 0 && <span className="rr-muted">无正式产物</span>}
        {artifacts.map((a) => (
          <Button key={a.id} size="sm" variant={a.id === artifact?.id ? 'primary' : 'secondary'} onClick={() => setSelectedArtifactId(a.id)}>
            {a.artifact_type} · {a.status}
          </Button>
        ))}
      </div>

      {artifact ? (
        <ArtifactWorkspace
          artifact={artifact}
          revisions={revisions}
          selectedRevisionId={revisions[revisions.length - 1]?.id ?? null}
          onSelectRevision={() => undefined}
          evidence={evidenceQuery.data?.items ?? []}
          canWrite={false}
          canOverride={false}
        />
      ) : (
        <div className="rr-panel" style={{ padding: 16 }}>暂无 Report/Plan 产物。</div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
        <div className="rr-panel" style={{ padding: 12 }}>
          <strong style={{ display: 'block', marginBottom: 8 }}>Quality Gate</strong>
          {revisions.map((r) => (
            <div key={r.id} className="rr-list-row" style={{ gap: 8 }}>
              <span>v{r.revision_no}</span>
              <StatusBadge label={r.quality_status ?? 'PENDING'} tone={['PASS', 'OVERRIDDEN'].includes(r.quality_status ?? '') ? 'success' : 'warning'} size="small" />
              <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>validation={r.validation_status}</span>
            </div>
          ))}
        </div>
        <div className="rr-panel" style={{ padding: 12 }}>
          <strong style={{ display: 'block', marginBottom: 8 }}>Token 与成本用量 / Finalization</strong>
          <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>Finalization 状态：{session.finalization?.status ?? '—'}</div>
          {(session.finalization?.stages ?? []).map((st) => (
            <div key={st.stage} className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{st.stage}: {st.status}</div>
          ))}
          <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>执行记录：{(runsQuery.data?.runs ?? []).length} 个 Run</div>
        </div>
        <div className="rr-panel" style={{ padding: 12 }}>
          <strong style={{ display: 'block', marginBottom: 8 }}>Knowledge Nomination</strong>
          {(nominationsQuery.data?.items ?? []).length === 0 ? (
            <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>暂无知识提名记录。</div>
          ) : (
            (nominationsQuery.data?.items ?? []).map((n) => (
              <div key={n.id} className="rr-list-row" style={{ gap: 8 }}>
                <span>{n.title}</span>
                <StatusBadge label={n.status} tone="info" size="small" />
              </div>
            ))
          )}
        </div>
        <div className="rr-panel" style={{ padding: 12 }}>
          <strong style={{ display: 'block', marginBottom: 8 }}>执行记录</strong>
          {(runsQuery.data?.runs ?? []).map((r) => (
            <div key={r.id} className="rr-list-row" style={{ gap: 8 }}>
              <span>{r.run_type}</span>
              <StatusBadge label={r.status} tone={r.status === 'SUCCESS' ? 'success' : 'neutral'} size="small" />
              <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>轮数 {r.rounds_used ?? 0}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
