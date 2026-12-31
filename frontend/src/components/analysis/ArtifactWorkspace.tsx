import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { Artifact, ArtifactRevision } from '@/api/analysis';
import { getRevisionQuality, overrideQualityWarning } from '@/api/analysis';
import type { EvidenceItem } from '@/api/evidence';
import MarkdownContent from '@/components/ui/MarkdownContent';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';

export function parseRevisionContent(content: string): { frontmatter: Record<string, unknown>; body: string } {
  const text = String(content ?? '').replace(/\r\n/g, '\n');
  if (!text.startsWith('---\n')) return { frontmatter: {}, body: text };
  const end = text.indexOf('\n---', 4);
  if (end < 0) return { frontmatter: {}, body: text };
  const raw = text.slice(4, end);
  const body = text.slice(end + 4).replace(/^\n+/, '');
  const frontmatter: Record<string, unknown> = {};
  for (const line of raw.split('\n')) {
    const idx = line.indexOf(':');
    if (idx <= 0) continue;
    const key = line.slice(0, idx).trim();
    const value = line.slice(idx + 1).trim();
    frontmatter[key] = value.startsWith('[') ? value.replace(/^\[|\]$/g, '').split(',').map((s) => s.trim().replace(/^"|"$/g, '')).filter(Boolean) : value;
  }
  return { frontmatter, body };
}

export function diffLines(prev: string, next: string): Array<{ type: 'same' | 'added' | 'removed'; text: string }> {
  const a = String(prev ?? '').split('\n');
  const b = String(next ?? '').split('\n');
  const out: Array<{ type: 'same' | 'added' | 'removed'; text: string }> = [];
  const max = Math.max(a.length, b.length);
  for (let i = 0; i < max; i += 1) {
    if (a[i] === b[i]) { if (a[i] !== undefined) out.push({ type: 'same', text: a[i] }); }
    else {
      if (a[i] !== undefined) out.push({ type: 'removed', text: a[i] });
      if (b[i] !== undefined) out.push({ type: 'added', text: b[i] });
    }
  }
  return out;
}

interface Props {
  artifact: Artifact | null;
  revisions: ArtifactRevision[];
  selectedRevisionId: string | null;
  onSelectRevision: (id: string) => void;
  evidence: EvidenceItem[];
  canWrite?: boolean;
  canOverride?: boolean;
  onEdit?: (content: string) => void;
}

export default function ArtifactWorkspace({ artifact, revisions, selectedRevisionId, onSelectRevision, evidence, canWrite, canOverride, onEdit }: Props) {
  const [showDiff, setShowDiff] = useState(false);
  const [overrideReason, setOverrideReason] = useState('');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [overrideError, setOverrideError] = useState('');
  const selected = revisions.find((r) => r.id === selectedRevisionId) ?? revisions[revisions.length - 1] ?? artifact?.current_revision ?? null;
  const prev = revisions.find((r) => r.id === selected?.parent_revision_id) ?? (revisions.length > 1 ? revisions[revisions.length - 2] : null);
  const parsed = useMemo(() => parseRevisionContent(selected?.content ?? ''), [selected?.content]);
  const qualityQuery = useQuery({
    queryKey: ['revision-quality', selected?.id],
    queryFn: () => getRevisionQuality(selected!.id),
    enabled: !!selected?.id,
    retry: false,
  });

  if (!artifact) {
    return <div className="rr-panel" style={{ padding: 24 }}>暂无报告产物。</div>;
  }
  const evidenceById = new Map(evidence.map((ev) => [ev.evidence_id || ev.id || '', ev]));
  const coveredIds = new Set(evidence.map((ev) => ev.evidence_id || ev.id || ''));
  const referenced = Array.isArray(parsed.frontmatter.evidence_ids) ? (parsed.frontmatter.evidence_ids as string[]) : [];

  const submitOverride = async () => {
    if (!selected) return;
    setOverrideError('');
    try {
      await overrideQualityWarning(selected.id, overrideReason);
      await qualityQuery.refetch();
    } catch (err) {
      setOverrideError(err instanceof Error ? err.message : '覆盖失败');
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }} data-testid="artifact-workspace">
      <div className="rr-panel" style={{ padding: 12, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{artifact.artifact_type === 'PLAN' ? 'Plan' : 'Report'}</strong>
        <StatusBadge label={artifact.status} tone={artifact.status === 'FROZEN' ? 'neutral' : 'info'} size="small" />
        <select aria-label="选择 Revision" value={selected?.id ?? ''} onChange={(e) => onSelectRevision(e.target.value)}>
          {revisions.map((r) => <option key={r.id} value={r.id}>v{r.revision_no} · {r.quality_status ?? 'PENDING'}</option>)}
        </select>
        {prev && <Button size="sm" variant="secondary" onClick={() => setShowDiff((v) => !v)}>{showDiff ? '隐藏 Diff' : '查看 Diff'}</Button>}
        {canWrite && onEdit && selected && (
          <Button size="sm" variant="secondary" onClick={() => { setDraft(selected.content); setEditing((v) => !v); }}>{editing ? '取消编辑' : '编辑报告'}</Button>
        )}
        {selected?.template_key && <span className="rr-muted mono" style={{ fontSize: 'var(--text-xs)' }}>{selected.template_key}/{selected.template_version}</span>}
      </div>

      {selected && (
        <div className="rr-panel" style={{ padding: 16 }} data-testid="artifact-viewer">
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 'var(--text-xs)' }} className="rr-muted">
            <span>模板：{String(parsed.frontmatter.template_key ?? selected.template_key ?? '—')}</span>
            <span>版本：{String(parsed.frontmatter.template_version ?? selected.template_version ?? '—')}</span>
            <span>状态：{String(parsed.frontmatter.status ?? '—')}</span>
            <span>风险数：{String(parsed.frontmatter.risks ?? '—')}</span>
          </div>
          {showDiff && prev ? (
            <pre className="rr-code-block" style={{ whiteSpace: 'pre-wrap', maxHeight: 420, overflow: 'auto' }}>
              {diffLines(prev.content, selected.content).map((line, idx) => (
                <div key={idx} style={{ background: line.type === 'added' ? 'rgba(34,197,94,0.12)' : line.type === 'removed' ? 'rgba(239,68,68,0.12)' : undefined }}>
                  {line.type === 'added' ? '+ ' : line.type === 'removed' ? '- ' : '  '}{line.text}
                </div>
              ))}
            </pre>
          ) : (
            <MarkdownContent content={parsed.body} />
          )}
        </div>
      )}

      {selected && (
        <div className="rr-panel" style={{ padding: 12 }} data-testid="quality-panel">
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
            <strong>质量检查</strong>
            <StatusBadge label={selected.quality_status ?? qualityQuery.data?.quality_status ?? 'PENDING'} tone={['PASS', 'OVERRIDDEN'].includes(selected.quality_status ?? '') ? 'success' : 'warning'} size="small" />
          </div>
          {(qualityQuery.data?.checks ?? []).map((c) => (
            <div key={c.id} className="rr-list-row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <StatusBadge label={c.layer} tone="info" size="small" />
              <StatusBadge label={c.status} tone={c.status === 'PASS' ? 'success' : 'error'} size="small" />
              <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{c.findings.map((f) => String(f.message ?? f.code ?? '')).join('；') || '无问题'}</span>
            </div>
          ))}
          {canOverride && selected.quality_status === 'NEEDS_REVISION' && (
            <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
              <input aria-label="覆盖原因" className="knowledge-input" placeholder="填写覆盖语义警告原因" value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} />
              <Button size="sm" variant="secondary" onClick={() => void submitOverride()}>确认覆盖</Button>
            </div>
          )}
          {overrideError && <div className="rr-banner error">{overrideError}</div>}
        </div>
      )}

      {editing && selected && onEdit && (
        <div className="rr-panel" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <textarea aria-label="报告正文" className="knowledge-input mono" style={{ minHeight: 240 }} value={draft} onChange={(e) => setDraft(e.target.value)} />
          <div style={{ display: 'flex', gap: 8 }}>
            <Button size="sm" variant="primary" onClick={() => { onEdit(draft); setEditing(false); }}>保存为新 Revision</Button>
          </div>
        </div>
      )}

      <div className="rr-panel" style={{ padding: 12 }} data-testid="evidence-list">
        <strong style={{ display: 'block', marginBottom: 8 }}>证据（{evidence.length}）</strong>
        {evidence.length === 0 && <div className="rr-muted">暂无证据记录。</div>}
        {evidence.map((ev, idx) => {
          const eid = ev.evidence_id || ev.id || '';
          return (
            <div key={eid || idx} className="rr-list-row" style={{ gap: 8, alignItems: 'flex-start' }}>
              <span className="mono" style={{ fontSize: 'var(--text-xs)' }}>S{idx + 1}</span>
              <span className="mono" style={{ fontSize: 'var(--text-xs)' }} data-evidence-id={eid}>{eid}</span>
              {referenced.includes(eid) && <StatusBadge label="已引用" tone="success" size="small" />}
              <span className="rr-truncate" style={{ fontSize: 'var(--text-xs)' }}>{String(ev.content ?? '').slice(0, 120)}</span>
            </div>
          );
        })}
        {referenced.length > 0 && (
          <div style={{ marginTop: 6, fontSize: 'var(--text-xs)' }} className="rr-muted">
            引用解析：{referenced.map((eid) => `${eid}:${coveredIds.has(eid) ? '已解析' : '缺失'}`).join(' · ')}
            {evidenceById.size === 0 && '（无证据列表）'}
          </div>
        )}
      </div>
    </div>
  );
}
