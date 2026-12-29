import { useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, FileText, Link2, RefreshCw } from 'lucide-react';
import type { EvidenceItem } from '@/api/evidence';
import { dimensionDefs } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime, formatTimeAgo, summarizeValue } from '@/utils/format';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';

/** 后端 EvidenceType 枚举（reqradar/kernel/enums.py）+ 历史 payload 别名。 */
const evidenceTypeLabels: Record<string, string> = {
  code_evidence: '代码证据',
  requirement_ref: '需求引用',
  architecture_doc: '架构文档',
  git_history: 'Git 历史',
  memory_ref: '记忆引用',
  tool_output: '工具输出',
  inference: '推理推断',
  constraint: '约束',
  risk_indicator: '风险指标',
  verification_result: '验证结果',
  code: '代码',
  document: '文档',
  requirement: '需求',
  knowledge: '知识',
  analysis: '分析',
  runtime: '运行时',
  git: 'Git 记录',
  graph: '关系',
  tool: '工具结果',
  fact: '事实',
  citation: '引用',
  metric: '指标',
};

export function evidenceTypeLabel(type: string | null | undefined): string {
  if (!type) return '证据';
  return evidenceTypeLabels[type] ?? type;
}

const confidenceTone: Record<string, 'success' | 'warning' | 'error' | 'neutral'> = {
  high: 'success',
  medium: 'warning',
  low: 'error',
  unknown: 'neutral',
};

/** 后端 EvidenceStatus 枚举 + 历史状态别名；未知状态保留原文并使用 neutral。 */
const statusLabels: Record<string, { label: string; tone: 'success' | 'warning' | 'error' | 'neutral' | 'info' }> = {
  discovered: { label: '已发现', tone: 'info' },
  verified: { label: '已验证', tone: 'success' },
  challenged: { label: '已质疑', tone: 'warning' },
  superseded: { label: '已替代', tone: 'neutral' },
  deprecated: { label: '已废弃', tone: 'warning' },
  pending: { label: '待验证', tone: 'warning' },
  rejected: { label: '已拒绝', tone: 'error' },
  approved: { label: '已采信', tone: 'success' },
  active: { label: '有效', tone: 'success' },
  stale: { label: '已过期', tone: 'warning' },
  confirmed: { label: '已确认', tone: 'success' },
  inferred: { label: '推断', tone: 'warning' },
  rejected_or_stale: { label: '已失效', tone: 'neutral' },
};

export function evidenceStatusMeta(status: string | null | undefined) {
  if (!status) return undefined;
  return statusLabels[status] ?? { label: status, tone: 'neutral' as const };
}

const dimensionName = (id: string) => dimensionDefs.find((d) => d.id === id)?.name ?? id;

interface EvidenceListProps {
  items: EvidenceItem[];
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
  sessionStatus?: string | null;
  /** 报告引用 [S1] 定位时使用，按数组顺序生成 S1..Sn */
  highlightCode?: string | null;
  compact?: boolean;
  onSelectEvidence?: (item: EvidenceItem, code: string) => void;
}

export default function EvidenceList({
  items,
  loading = false,
  error = false,
  onRetry,
  sessionStatus,
  highlightCode,
  compact = false,
  onSelectEvidence,
}: EvidenceListProps) {
  const [typeFilter, setTypeFilter] = useState('');
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const indexed = useMemo(() => items.map((item, index) => ({ item, code: `S${index + 1}` })), [items]);
  const types = useMemo(() => Array.from(new Set(items.map((i) => i.evidence_type).filter(Boolean))), [items]);
  const visible = useMemo(
    () => indexed.filter(({ item }) => !typeFilter || item.evidence_type === typeFilter),
    [indexed, typeFilter],
  );
  const grouped = useMemo(() => {
    const map = new Map<string, typeof visible>();
    for (const row of visible) {
      const dims = row.item.dimension_refs?.length ? row.item.dimension_refs : ['unassigned'];
      for (const dim of dims) {
        const list = map.get(dim) ?? [];
        list.push(row);
        map.set(dim, list);
      }
    }
    return Array.from(map.entries());
  }, [visible]);

  const firstDimensionByCode = useMemo(() => {
    const map = new Map<string, string>();
    for (const [dim, rows] of grouped) {
      for (const { code } of rows) {
        if (!map.has(code)) map.set(code, dim);
      }
    }
    return map;
  }, [grouped]);

  const running = sessionStatus === 'RUNNING' || sessionStatus === 'CHECKPOINTING' || sessionStatus === 'CREATED' || sessionStatus === 'READY' || sessionStatus === 'WAITING_INPUT';
  const emptyText = (() => {
    if (running) return '等待 AI 推理产出证据…';
    if (sessionStatus === 'FAILED' || sessionStatus === 'TIMEOUT' || sessionStatus === 'ABORTED') {
      return '本次分析未成功完成，未产出证据。可查看事件流或重试分析。';
    }
    if (sessionStatus === 'CANCELLED' || sessionStatus === 'CANCELLING') {
      return '本次分析已取消，未产出证据。';
    }
    if (sessionStatus === 'COMPLETED') {
      return '本次分析已完成，未产出证据记录。';
    }
    return '暂无证据记录。';
  })();

  if (loading) {
    return (
      <div aria-busy="true" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {Array.from({ length: 3 }).map((_, i) => <span key={i} className="rr-skeleton rr-skeleton-block" style={{ height: 64 }} />)}
      </div>
    );
  }

  if (error) {
    return (
      <div style={{ fontSize: 'var(--text-sm)', color: 'var(--state-error)', display: 'flex', flexDirection: 'column', gap: 8 }}>
        <span>证据清单加载失败</span>
        {onRetry && <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={onRetry}>重试</Button>}
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div style={{ padding: '12px 0', fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', lineHeight: 1.7 }}>
        {emptyText}
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {types.length > 1 && (
        <div className="rr-chip-row">
          <button type="button" className={`knowledge-stat-pill${!typeFilter ? ' active' : ''}`} style={!typeFilter ? { borderColor: 'var(--rr-accent-border)', background: 'var(--rr-accent-bg)' } : undefined} onClick={() => setTypeFilter('')}>全部 {items.length}</button>
          {types.map((t) => (
            <button key={t} type="button" className={`knowledge-stat-pill${typeFilter === t ? ' active' : ''}`} style={typeFilter === t ? { borderColor: 'var(--rr-accent-border)', background: 'var(--rr-accent-bg)' } : undefined} onClick={() => setTypeFilter(typeFilter === t ? '' : t)}>
              {evidenceTypeLabel(t)}
            </button>
          ))}
        </div>
      )}

      {grouped.map(([dim, rows]) => (
        <section key={dim} aria-label={dim === 'unassigned' ? '未归类维度' : dimensionName(dim)}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
            <span style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--color-text-secondary)' }}>
              {dim === 'unassigned' ? '未归类维度' : dimensionName(dim)}
            </span>
            <span className="rr-muted">{rows.length} 条</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {rows.map(({ item, code }) => {
              const id = item.evidence_id || item.id || code;
              const expanded = expandedId === id || highlightCode === code;
              const highlighted = highlightCode === code;
              const conf = item.confidence ? String(item.confidence).toLowerCase() : '';
              const statusCfg = evidenceStatusMeta(item.status);
              const source = item.source_uri || item.source || '未提供来源';
              const isLinkSource = /^https?:\/\//i.test(source);
              return (
                <article
                  key={`${dim}-${id}`}
                  id={firstDimensionByCode.get(code) === dim ? `evidence-${code}` : undefined}
                  role="button"
                  tabIndex={0}
                  aria-expanded={expanded}
                  onClick={() => {
                    setExpandedId(expanded ? null : id);
                    onSelectEvidence?.(item, code);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setExpandedId(expanded ? null : id);
                      onSelectEvidence?.(item, code);
                    }
                  }}
                  style={{
                    border: `1px solid ${highlighted ? 'var(--rr-accent)' : 'var(--color-border)'}`,
                    borderRadius: 'var(--radius-md)',
                    padding: compact ? '8px 10px' : '10px 12px',
                    background: highlighted ? 'var(--rr-accent-bg)' : 'var(--color-surface)',
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <code style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: highlighted ? 'var(--rr-accent)' : 'var(--color-text-secondary)' }}>{code}</code>
                    <StatusBadge label={evidenceTypeLabel(item.evidence_type)} tone="info" size="small" />
                    {conf && <StatusBadge label={`可信度 ${conf === 'high' ? '高' : conf === 'medium' ? '中' : conf === 'low' ? '低' : conf}`} tone={confidenceTone[conf] ?? 'neutral'} size="small" />}
                    {typeof item.confidence_score === 'number' && !conf && <span className="rr-muted">置信度 {formatConfidence(item.confidence_score)}</span>}
                    {statusCfg && <StatusBadge label={statusCfg.label} tone={statusCfg.tone} size="small" />}
                    <span style={{ marginLeft: 'auto', color: 'var(--color-text-tertiary)', display: 'inline-flex' }}>
                      {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                    </span>
                  </div>
                  {!expanded && (
                    <div className="rr-clamp-2" style={{ marginTop: 6, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 1.55 }}>
                      {summarizeValue(item.content, 180)}
                    </div>
                  )}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                    <Link2 size={12} />
                    <span className="rr-truncate" title={source}>{source}</span>
                    {(item.observed_at || item.created_at) && (
                      <span title={formatDateTime(item.observed_at ?? item.created_at)} style={{ marginLeft: 'auto', flexShrink: 0 }}>
                        {formatTimeAgo(item.observed_at ?? item.created_at)}
                      </span>
                    )}
                  </div>
                  {expanded && (
                    <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--color-divider)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                      <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.65 }}>{item.content}</div>
                      {source !== '未提供来源' && (
                        <div style={{ marginTop: 6 }}>
                          {isLinkSource ? (
                            <a href={source} target="_blank" rel="noreferrer" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                              <FileText size={12} /> 查看来源：{source}
                            </a>
                          ) : (
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                              <FileText size={12} /> 来源：<code>{source}</code>
                            </span>
                          )}
                        </div>
                      )}
                      {item.dimension_refs && item.dimension_refs.length > 1 && (
                        <div style={{ marginTop: 4 }}>关联维度：{item.dimension_refs.map(dimensionName).join('、')}</div>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}
