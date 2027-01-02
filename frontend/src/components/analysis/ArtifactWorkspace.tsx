import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { message as antdMessage } from 'antd';
import { Check, Copy, Download, PencilLine, ShieldCheck } from 'lucide-react';
import type { Artifact, ArtifactRevision } from '@/api/analysis';
import { getRevisionQuality, overrideQualityWarning } from '@/api/analysis';
import type { EvidenceItem } from '@/api/evidence';
import MarkdownContent from '@/components/ui/MarkdownContent';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';
import { evidenceTypeLabel, qualityStatusMeta } from '@/constants/analysisLabels';
import DiffView, { diffLines } from './DiffView';

export { diffLines };

export function parseRevisionContent(content: string): { frontmatter: Record<string, unknown>; body: string; rawFrontmatter: string } {
  const text = String(content ?? '').replace(/\r\n/g, '\n');
  if (!text.startsWith('---\n')) return { frontmatter: {}, body: text, rawFrontmatter: '' };
  const end = text.indexOf('\n---', 4);
  if (end < 0) return { frontmatter: {}, body: text, rawFrontmatter: '' };
  const raw = text.slice(4, end);
  const body = text.slice(end + 4).replace(/^\n+/, '');
  const frontmatter: Record<string, unknown> = {};
  for (const line of raw.split('\n')) {
    const idx = line.indexOf(':');
    if (idx <= 0) continue;
    const key = line.slice(0, idx).trim();
    const value = line.slice(idx + 1).trim();
    frontmatter[key] = value.startsWith('[')
      ? value.replace(/^\[|\]$/g, '').split(',').map((s) => s.trim().replace(/^"|"$/g, '')).filter(Boolean)
      : value;
  }
  return { frontmatter, body, rawFrontmatter: raw };
}

export type ArtifactSection = 'report' | 'diff' | 'evidence';

const TEMPLATE_LABELS: Record<string, string> = {
  REQUIREMENT_ANALYSIS: '需求分析报告',
  PLAN: '实施计划（Plan）',
};

interface Props {
  artifact: Artifact | null;
  revisions: ArtifactRevision[];
  selectedRevisionId: string | null;
  onSelectRevision: (id: string) => void;
  evidence: EvidenceItem[];
  canWrite?: boolean;
  canOverride?: boolean;
  onEdit?: (content: string) => Promise<void> | void;
  /** 外部受控 Tab（工作空间中栏 4 Tab 时隐藏内部 Tab 条） */
  section?: ArtifactSection;
  onSectionChange?: (s: ArtifactSection) => void;
  hideTabs?: boolean;
  emptyAction?: React.ReactNode;
}

export default function ArtifactWorkspace({
  artifact,
  revisions,
  selectedRevisionId,
  onSelectRevision,
  evidence,
  canWrite,
  canOverride,
  onEdit,
  section: controlledSection,
  onSectionChange,
  hideTabs = false,
  emptyAction,
}: Props) {
  const [innerSection, setInnerSection] = useState<ArtifactSection>('report');
  const [overrideReason, setOverrideReason] = useState('');
  const [editing, setEditing] = useState(false);
  const [draftBody, setDraftBody] = useState('');
  const [overrideError, setOverrideError] = useState('');
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState('');
  const [qualityOpen, setQualityOpen] = useState(false);
  const [highlightedCode, setHighlightedCode] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const section = controlledSection ?? innerSection;
  const setSection = (next: ArtifactSection) => {
    setInnerSection(next);
    onSectionChange?.(next);
  };

  const selected = revisions.find((r) => r.id === selectedRevisionId) ?? revisions[revisions.length - 1] ?? artifact?.current_revision ?? null;
  const prev = selected?.parent_revision_id
    ? revisions.find((r) => r.id === selected.parent_revision_id) ?? null
    : revisions.length > 1
      ? revisions[revisions.length - 2]
      : null;
  const parsed = useMemo(() => parseRevisionContent(selected?.content ?? ''), [selected?.content]);

  const qualityQuery = useQuery({
    queryKey: ['revision-quality', selected?.id],
    queryFn: () => getRevisionQuality(selected!.id),
    enabled: !!selected?.id,
    retry: false,
  });

  const evidenceLabels = useMemo(() => {
    const map: Record<string, string> = {};
    evidence.forEach((ev, idx) => {
      const eid = String(ev.evidence_id || ev.id || '');
      if (eid) map[eid] = `S${idx + 1}`;
    });
    return map;
  }, [evidence]);

  const codeToEid = useMemo(() => {
    const map: Record<string, string> = {};
    Object.entries(evidenceLabels).forEach(([eid, code]) => { map[code] = eid; });
    return map;
  }, [evidenceLabels]);

  if (!artifact && section !== 'evidence') {
    return (
      <div style={{ padding: 40, textAlign: 'center', color: 'var(--color-text-secondary)' }} data-testid="artifact-workspace">
        <div style={{ fontSize: 15, fontWeight: 600, color: 'var(--color-text-primary)', marginBottom: 6 }}>当前会话还没有报告产物</div>
        <p style={{ fontSize: 13, margin: '0 0 16px' }}>发起一次全量分析或增量探索，模型执行完成后报告会自动生成在这里。</p>
        {emptyAction}
      </div>
    );
  }

  const referenced = Array.isArray(parsed.frontmatter.evidence_ids) ? (parsed.frontmatter.evidence_ids as string[]) : [];
  const qualityLabel = selected?.quality_status ?? qualityQuery.data?.quality_status ?? 'PENDING';
  const qMeta = qualityStatusMeta(qualityLabel);
  const templateLabel = TEMPLATE_LABELS[String(selected?.template_key || parsed.frontmatter.template_key || '')] || String(selected?.template_key || '');

  const handleCitationClick = (code: string) => {
    const clean = code.replace(/^\[|\]$/g, '');
    const eid = codeToEid[clean];
    if (!eid) return;
    setHighlightedCode(codeToEid ? clean : eid);
    setSection('evidence');
    window.setTimeout(() => {
      document.querySelector(`[data-evidence-card="${CSS.escape(eid)}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }, 40);
  };

  const [exportOpen, setExportOpen] = useState(false);
  const exportMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!exportOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExportOpen(false);
    };
    const handlePointerDown = (event: PointerEvent) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(event.target as Node)) {
        setExportOpen(false);
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('pointerdown', handlePointerDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('pointerdown', handlePointerDown);
    };
  }, [exportOpen]);

  const exportRevision = (format: 'md' | 'html' | 'json') => {
    setExportOpen(false);
    if (!selected) return;
    const baseName = `${(artifact?.artifact_type ?? 'REPORT').toLowerCase()}-v${selected.revision_no}`;
    let content = selected.content;
    let mime = 'text/markdown;charset=utf-8';
    let ext = 'md';
    if (format === 'html') {
      const escaped = selected.content
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
      content = `<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n<title>${baseName}</title>\n</head>\n<body>\n<pre style="white-space:pre-wrap;word-break:break-word;font-family:inherit">${escaped}</pre>\n</body>\n</html>\n`;
      mime = 'text/html;charset=utf-8';
      ext = 'html';
    } else if (format === 'json') {
      content = JSON.stringify(
        {
          artifact_type: artifact?.artifact_type ?? 'REPORT',
          revision_no: selected.revision_no,
          frontmatter: parsed.frontmatter,
          content: selected.content,
        },
        null,
        2,
      );
      mime = 'application/json;charset=utf-8';
      ext = 'json';
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${baseName}.${ext}`;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    antdMessage.success(`已导出 ${baseName}.${ext}`);
  };

  const submitOverride = async () => {
    if (!selected) return;
    setOverrideError('');
    try {
      await overrideQualityWarning(selected.id, overrideReason);
      setOverrideReason('');
      await qualityQuery.refetch();
    } catch (err) {
      setOverrideError(err instanceof Error ? err.message : '覆盖失败');
    }
  };

  const saveEdit = async () => {
    if (!onEdit || !selected || saving) return;
    setSaving(true);
    setEditError('');
    try {
      const content = parsed.rawFrontmatter
        ? `---\n${parsed.rawFrontmatter}\n---\n\n${draftBody.trimStart()}`
        : draftBody;
      await onEdit(content);
      setEditing(false);
    } catch (err) {
      setEditError(err instanceof Error ? err.message : '保存 Revision 失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }} data-testid="artifact-workspace">
      {!hideTabs && (
        <div className="ws-tabs" role="tablist" aria-label="产物视图">
          <button type="button" role="tab" aria-selected={section === 'report'} className={`ws-tab${section === 'report' ? ' active' : ''}`} onClick={() => setSection('report')}>报告正文</button>
          <button type="button" role="tab" aria-selected={section === 'diff'} className={`ws-tab${section === 'diff' ? ' active' : ''}`} disabled={!prev} title={prev ? undefined : '当前只有一个版本，暂无对比基准'} onClick={() => setSection('diff')}>版本对比</button>
          <button type="button" role="tab" aria-selected={section === 'evidence'} className={`ws-tab${section === 'evidence' ? ' active' : ''}`} onClick={() => setSection('evidence')}>证据 ({evidence.length})</button>
          <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8 }}>
            <select aria-label="选择 Revision" className="rr-select" value={selected?.id ?? ''} onChange={(e) => onSelectRevision(e.target.value)}>
              {revisions.map((r) => <option key={r.id} value={r.id}>v{r.revision_no} · {qualityStatusMeta(r.quality_status).label}</option>)}
            </select>
          </div>
        </div>
      )}

      {editing && selected ? (
        <div className="ws-doc-scroll" data-testid="artifact-editor">
          <div className="ws-doc-canvas" style={{ maxWidth: 1180 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 15 }}>编辑报告正文</strong>
              <span className="rr-muted" style={{ fontSize: 12 }}>仅编辑正文 Markdown，Frontmatter 与元数据由服务端自动规范化</span>
              <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
                <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>取消编辑</Button>
                <Button size="sm" variant="primary" loading={saving} onClick={() => void saveEdit()}>保存为新 Revision</Button>
              </div>
            </div>
            {editError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{editError}</div>}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 16 }}>
              <div>
                <div style={{ fontSize: 12, fontWeight: 600, color: '#71717A', marginBottom: 6 }}>Markdown 正文</div>
                <textarea
                  aria-label="报告正文"
                  className="rr-textarea mono"
                  style={{ minHeight: 'calc(100vh - 270px)', fontSize: 13, lineHeight: 1.65 }}
                  value={draftBody}
                  onChange={(e) => setDraftBody(e.target.value)}
                />
              </div>
              <div>
                <div style={{ fontSize: 12, fontWeight: 600, color: '#71717A', marginBottom: 6 }}>实时预览</div>
                <div style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: '14px 18px', minHeight: 360, maxHeight: 'calc(100vh - 270px)', overflowY: 'auto' }}>
                  <MarkdownContent content={draftBody} evidenceLabels={evidenceLabels} onCitationClick={handleCitationClick} headingOffset={1} />
                </div>
              </div>
            </div>
          </div>
        </div>
      ) : section === 'evidence' ? (
        <div className="ws-doc-scroll" data-testid="evidence-list">
          <div className="ws-doc-canvas" style={{ maxWidth: 960 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
              <strong style={{ fontSize: 15 }}>证据库（{evidence.length} 条）</strong>
              <span className="rr-muted" style={{ fontSize: 12 }}>
                {evidence.length === 0
                  ? '暂无可展示的证据'
                  : artifact
                    ? `编号 S1–S${evidence.length} 与报告正文引用一一对应`
                    : `编号 S1–S${evidence.length}（当前会话暂无报告产物）`}
              </span>
            </div>
            {evidence.length === 0 && <div className="rr-muted">暂无证据记录。发起分析后，检索到的代码与知识证据会归集到这里。</div>}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {evidence.map((ev, idx) => {
                const eid = String(ev.evidence_id || ev.id || '');
                const code = `S${idx + 1}`;
                const isHi = highlightedCode === code;
                const src = String(ev.source ?? ev.source_uri ?? '').trim();
                const evAny = ev as unknown as Record<string, unknown>;
                return (
                  <div
                    key={eid || idx}
                    data-evidence-card={eid}
                    data-evidence-id={eid}
                    style={{
                      border: `1px solid ${isHi ? 'var(--rr-accent)' : 'var(--color-border)'}`,
                      boxShadow: isHi ? '0 0 0 3px var(--rr-accent-tint)' : undefined,
                      borderRadius: 8, padding: '10px 12px', background: isHi ? '#FCFBFF' : '#fff',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                      <span className="ws-tag">{code}</span>
                      <StatusBadge label={evidenceTypeLabel(String(ev.evidence_type || evAny.type || ''))} tone="info" size="small" />
                      {referenced.includes(eid) && <StatusBadge label="报告已引用" tone="success" size="small" />}
                      {src && <span className="rr-muted rr-truncate" style={{ fontSize: 12, maxWidth: 360 }} title={src}>{src}</span>}
                      <button
                        type="button"
                        className="ws-pill-btn"
                        style={{ marginLeft: 'auto', height: 22, fontSize: 11 }}
                        title={`完整证据 ID：${eid}`}
                        onClick={() => { void navigator.clipboard?.writeText(eid); setCopiedId(eid); window.setTimeout(() => setCopiedId(null), 1200); }}
                      >
                        {copiedId === eid ? <Check size={11} /> : <Copy size={11} />}
                        {copiedId === eid ? '已复制' : `ID …${eid.slice(-4)}`}
                      </button>
                    </div>
                    <div style={{ fontSize: 13, lineHeight: 1.6, color: '#27272A', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                      {String(ev.content ?? '')}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        <div className="ws-doc-scroll">
          <div className="ws-doc-canvas" data-testid="artifact-viewer">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', paddingBottom: 12, marginBottom: 14, borderBottom: '1px solid #F3F4F6' }}>
              <strong style={{ fontSize: 15 }}>{artifact?.artifact_type === 'PLAN' ? 'Plan 方案' : '分析报告'}</strong>
              <span className="rr-muted" style={{ fontSize: 12 }}>v{selected?.revision_no ?? '—'}</span>
              <StatusBadge label={qMeta.label} tone={qMeta.tone} dot size="small" />
              {artifact?.status === 'FROZEN' && <StatusBadge label="已冻结" tone="neutral" size="small" />}
              {templateLabel && <span className="rr-muted" style={{ fontSize: 12 }}>· {templateLabel}</span>}
              <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 }}>
                {hideTabs && (
                  <select aria-label="选择 Revision" className="rr-select" style={{ height: 28, fontSize: 12 }} value={selected?.id ?? ''} onChange={(e) => onSelectRevision(e.target.value)}>
                    {revisions.map((r) => <option key={r.id} value={r.id}>版本 v{r.revision_no} · {qualityStatusMeta(r.quality_status).label}</option>)}
                  </select>
                )}
                <div ref={exportMenuRef} style={{ position: 'relative' }}>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Download size={13} />}
                    aria-expanded={exportOpen}
                    onClick={() => setExportOpen((v) => !v)}
                  >
                    导出
                  </Button>
                  {exportOpen && (
                    <div
                      role="menu"
                      aria-label="选择导出格式"
                      style={{
                        position: 'absolute',
                        right: 0,
                        top: 32,
                        width: 168,
                        background: '#fff',
                        border: '1px solid var(--color-border)',
                        borderRadius: 8,
                        boxShadow: '0 8px 24px rgba(0,0,0,0.10)',
                        padding: 4,
                        zIndex: 60,
                      }}
                    >
                      <button type="button" role="menuitem" className="ws-item" style={{ fontSize: 13 }} onClick={() => exportRevision('md')}>
                        导出 Markdown (.md)
                      </button>
                      <button type="button" role="menuitem" className="ws-item" style={{ fontSize: 13 }} onClick={() => exportRevision('html')}>
                        导出 HTML (.html)
                      </button>
                      <button type="button" role="menuitem" className="ws-item" style={{ fontSize: 13 }} onClick={() => exportRevision('json')}>
                        导出 JSON (.json)
                      </button>
                    </div>
                  )}
                </div>
                {canWrite && onEdit && selected && (
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<PencilLine size={13} />}
                    onClick={() => { setDraftBody(parsed.body); setEditing(true); setEditError(''); }}
                  >
                    编辑报告
                  </Button>
                )}
              </div>
            </div>

            {section === 'diff' ? (
              prev && selected ? (
                <div>
                  <div className="rr-muted" style={{ fontSize: 12, marginBottom: 8 }}>
                    对比：v{prev.revision_no} → v{selected.revision_no}
                  </div>
                  <DiffView prev={prev.content} next={selected.content} />
                </div>
              ) : (
                <div className="rr-muted">暂无可对比的历史版本。</div>
              )
            ) : (
              <MarkdownContent content={parsed.body} evidenceLabels={evidenceLabels} onCitationClick={handleCitationClick} headingOffset={1} />
            )}

            {selected && section === 'report' && (
              <div
                data-testid="quality-panel"
                style={{ marginTop: 20, border: '1px solid var(--color-border)', borderRadius: 8, background: '#FAFAFA', overflow: 'hidden' }}
              >
                <button
                  type="button"
                  style={{ display: 'flex', alignItems: 'center', gap: 8, width: '100%', padding: '9px 12px', background: 'transparent', border: 'none', cursor: 'pointer', fontFamily: 'inherit', fontSize: 13, textAlign: 'left' }}
                  onClick={() => setQualityOpen((v) => !v)}
                  aria-expanded={qualityOpen || !['PASS', 'WARN', 'OVERRIDDEN'].includes(qualityLabel)}
                >
                  <ShieldCheck size={15} style={{ color: qMeta.tone === 'success' ? 'var(--state-success)' : 'var(--state-warning)' }} />
                  <StatusBadge label={qMeta.label} tone={qMeta.tone} size="small" />
                  <span className="rr-muted" style={{ fontSize: 12 }}>
                    共 {qualityQuery.data?.checks?.length ?? 0} 项检查记录 · 点击{qualityOpen ? '收起' : '展开'}明细
                  </span>
                </button>
                {(qualityOpen || !['PASS', 'WARN', 'OVERRIDDEN'].includes(qualityLabel)) && (
                  <div style={{ padding: '4px 12px 10px', background: '#fff', borderTop: '1px solid var(--color-divider)' }}>
                    {(qualityQuery.data?.checks ?? []).length === 0 && <div className="rr-muted" style={{ fontSize: 12, paddingTop: 8 }}>暂无详细质检记录。</div>}
                    {(qualityQuery.data?.checks ?? []).map((c) => (
                      <div key={c.id} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', flexWrap: 'wrap', padding: '7px 0', borderBottom: '1px solid #F4F4F5', fontSize: 13 }}>
                        <StatusBadge label={c.layer === 'DETERMINISTIC' ? '确定性检查' : '语义审查'} tone="info" size="small" />
                        <StatusBadge label={c.status === 'PASS' ? '通过' : c.status === 'WARN' ? '警告' : '未通过'} tone={c.status === 'PASS' ? 'success' : c.status === 'WARN' ? 'warning' : 'error'} size="small" />
                        <span style={{ flex: 1, minWidth: 180, color: '#3F3F46' }}>{c.findings.map((f) => String(f.message ?? f.code ?? '')).join('；') || '无问题发现'}</span>
                      </div>
                    ))}
                    {canOverride && selected.quality_status === 'NEEDS_REVISION' && (
                      <div style={{ display: 'flex', gap: 6, marginTop: 10, flexWrap: 'wrap' }}>
                        <input aria-label="覆盖原因" className="knowledge-input" style={{ flex: 1, minWidth: 200 }} placeholder="填写人工放行语义警告的原因" value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} />
                        <Button size="sm" variant="secondary" onClick={() => void submitOverride()}>确认放行</Button>
                      </div>
                    )}
                    {overrideError && <div className="rr-banner error" style={{ marginTop: 8 }}>{overrideError}</div>}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
