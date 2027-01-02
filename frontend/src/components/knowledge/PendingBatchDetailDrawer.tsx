import { useQuery } from '@tanstack/react-query';
import { Drawer, Spin } from 'antd';
import { AlertTriangle, ArrowRight, CheckCircle2, Copy, FileText, GitBranch, Layers, XCircle } from 'lucide-react';
import { getKnowledgeBatch } from '@/api/knowledge';
import type { PendingKnowledgeBatch } from '@/api/knowledge';
import { batchTypeConfig, edgeTypeConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatDateTime, truncateId } from '@/utils/format';
import { getBatchTypeLabel, getEdgeTypeLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

interface PendingBatchDetailDrawerProps {
  projectId: string;
  batchId: string | null;
  open: boolean;
  onClose: () => void;
  onOpenNode?: (nodeId: string) => void;
  onApprove?: (batch: PendingKnowledgeBatch) => void;
  onReject?: (batch: PendingKnowledgeBatch) => void;
  busy?: boolean;
  /** 当前项目角色是否具备审批能力（无能力仅展示详情，不显示操作按钮） */
  canReview?: boolean;
  /** 列表页已有的批次摘要（详情未返回时展示基础信息） */
  fallback?: PendingKnowledgeBatch | null;
}

const sectionStyle = {
  marginBottom: 18,
} as const;

const sectionTitleStyle = {
  fontSize: 'var(--text-xs)',
  fontWeight: 600,
  color: 'var(--color-text-tertiary)',
  textTransform: 'uppercase',
  letterSpacing: '0.04em',
  marginBottom: 8,
  display: 'flex',
  alignItems: 'center',
  gap: 6,
} as const;

export function isAnalysisOrigin(batch?: Pick<PendingKnowledgeBatch, 'operation_id'> | null): boolean {
  return Boolean(batch?.operation_id && batch.operation_id.startsWith('analysis:'));
}

function StatusBadge({ status }: { status: string }) {
  const map: Record<string, { color: string; bg: string; label: string }> = {
    pending_review: { color: 'var(--state-warning)', bg: 'var(--state-warning-bg)', label: '待审批' },
    approved: { color: 'var(--state-success)', bg: 'var(--state-success-bg)', label: '已通过' },
    rejected: { color: 'var(--state-error)', bg: 'var(--state-error-bg)', label: '已拒绝' },
  };
  const cfg = map[status] ?? { color: 'var(--color-text-tertiary)', bg: 'var(--color-bg-secondary)', label: status };
  return <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />;
}

function formatDiffValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'object') return JSON.stringify(value, null, 2);
  return String(value);
}

function ItemDiff({ diff }: { diff: NonNullable<NonNullable<PendingKnowledgeBatch['items']>[number]['diff']> }) {
  if (diff.kind !== 'update') return null;
  const changes = diff.changes ?? [];
  return (
    <div
      style={{
        marginTop: 8,
        border: '1px solid var(--color-border-light)',
        borderRadius: 6,
        padding: '8px 10px',
        background: 'var(--color-bg)',
      }}
    >
      <div style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--color-text-secondary)', marginBottom: 6 }}>
        变更对比{diff.target_version ? `（目标节点 v${diff.target_version}）` : ''}
      </div>
      {diff.historical ? (
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          批次已处理，目标节点为当前状态，不展示审批后的实时差异
        </div>
      ) : diff.target_missing ? (
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--state-warning)' }}>
          目标节点不存在或已删除，无法生成前后对比
        </div>
      ) : changes.length === 0 ? (
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>与当前节点内容一致（无字段变化）</div>
      ) : (
        <div style={{ display: 'grid', gap: 8 }}>
          {changes.map((change) => (
            <div key={change.field}>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 3 }}>
                {change.label || change.field}
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                <div>
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--state-error)', marginBottom: 2 }}>变更前</div>
                  <pre
                    style={{
                      margin: 0,
                      padding: '6px 8px',
                      borderRadius: 4,
                      background: 'var(--state-error-bg)',
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-secondary)',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      maxHeight: 180,
                      overflowY: 'auto',
                    }}
                  >
                    {formatDiffValue(change.before)}
                  </pre>
                </div>
                <div>
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--state-success)', marginBottom: 2 }}>变更后</div>
                  <pre
                    style={{
                      margin: 0,
                      padding: '6px 8px',
                      borderRadius: 4,
                      background: 'var(--state-success-bg)',
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-secondary)',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      maxHeight: 180,
                      overflowY: 'auto',
                    }}
                  >
                    {formatDiffValue(change.after)}
                  </pre>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function ItemCard({
  item,
  onOpenNode,
  refLabels,
}: {
  item: NonNullable<PendingKnowledgeBatch['items']>[number];
  onOpenNode?: (nodeId: string) => void;
  refLabels?: Record<string, string>;
}) {
  const payload = item.payload ?? {};
  const isEdge = item.item_type === 'edge';
  const title = typeof payload.title === 'string' ? payload.title : '';
  const content = typeof payload.content === 'string' ? payload.content : '';
  const fromRef = typeof payload.from_ref === 'string' ? payload.from_ref : '';
  const toRef = typeof payload.to_ref === 'string' ? payload.to_ref : '';
  const resolveRefLabel = (ref: string): string => {
    if (!ref) return '—';
    const resolved = refLabels?.[ref];
    if (resolved) return resolved;
    if (ref.startsWith('item-')) return ref;
    return truncateId(ref, 12);
  };
  const properties = (payload.properties ?? {}) as Record<string, unknown>;
  const propEntries = Object.entries(properties).filter(([, v]) => v !== undefined && v !== null && v !== '');
  const actionColor = item.action === 'create' ? 'var(--state-success)' : item.action === 'update' ? 'var(--state-info)' : 'var(--state-error)';
  const actionBg = item.action === 'create' ? 'var(--state-success-bg)' : item.action === 'update' ? 'var(--state-info-bg)' : 'var(--state-error-bg)';
  const actionLabel = item.action === 'create' ? '新建' : item.action === 'update' ? '更新' : '删除';
  const entityCfg = isEdge
    ? edgeTypeConfig[item.entity_type]
    : knowledgeTypeConfig[item.entity_type as keyof typeof knowledgeTypeConfig];
  const entityColor = entityCfg?.color ?? 'var(--color-text-tertiary)';
  const entityBg = 'var(--color-bg-secondary)';
  const entityLabel = isEdge ? getEdgeTypeLabel(item.entity_type) : getKnowledgeTypeLabel(item.entity_type);

  return (
    <div
      style={{
        border: '1px solid var(--color-border-light)',
        borderRadius: 'var(--radius-md)',
        padding: '12px 14px',
        background: 'var(--color-surface)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
        <span className="mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
          #{item.seq}
        </span>
        <span
          style={{
            fontSize: 'var(--text-xs)',
            fontWeight: 500,
            color: actionColor,
            background: actionBg,
            borderRadius: 4,
            padding: '1px 6px',
          }}
        >
          {actionLabel}
        </span>
        <span
          style={{
            fontSize: 'var(--text-xs)',
            fontWeight: 500,
            color: entityColor,
            background: entityBg,
            borderRadius: 4,
            padding: '1px 6px',
          }}
        >
          {isEdge ? `关系 · ${entityLabel}` : entityLabel}
        </span>
        {item.target_id && onOpenNode && (
          <button type="button" className="knowledge-link-btn" onClick={() => onOpenNode(item.target_id!)}>
            查看目标节点 <ArrowRight size={11} />
          </button>
        )}
      </div>

      {isEdge ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 'var(--text-xs)' }}>
          <code style={{ background: 'var(--color-bg)', padding: '2px 6px', borderRadius: 4 }} title={fromRef}>
            {resolveRefLabel(fromRef)}
          </code>
          <ArrowRight size={13} color="var(--color-text-tertiary)" />
          <span style={{ color: entityColor, fontWeight: 500 }}>{entityLabel}</span>
          <ArrowRight size={13} color="var(--color-text-tertiary)" />
          <code style={{ background: 'var(--color-bg)', padding: '2px 6px', borderRadius: 4 }} title={toRef}>
            {resolveRefLabel(toRef)}
          </code>
        </div>
      ) : (
        <>
          {title && (
            <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-text-primary)', marginBottom: 4, wordBreak: 'break-word' }}>
              {title}
            </div>
          )}
          {content && (
            <pre
              style={{
                margin: 0,
                fontSize: 'var(--text-xs)',
                color: 'var(--color-text-secondary)',
                fontFamily: 'inherit',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                lineHeight: 1.6,
                maxHeight: 180,
                overflowY: 'auto',
                background: 'var(--color-bg)',
                borderRadius: 6,
                padding: '8px 10px',
              }}
            >
              {content}
            </pre>
          )}
        </>
      )}

      {item.diff && <ItemDiff diff={item.diff} />}

      {propEntries.length > 0 && (
        <details style={{ marginTop: 8 }}>
          <summary style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', cursor: 'pointer' }}>
            属性字段 ({propEntries.length})
          </summary>
          <div
            style={{
              marginTop: 6,
              display: 'grid',
              gridTemplateColumns: '120px minmax(0, 1fr)',
              gap: '4px 8px',
              fontSize: 'var(--text-xs)',
            }}
          >
            {propEntries.map(([key, value]) => (
              <div key={key} style={{ display: 'contents' }}>
                <span className="mono" style={{ color: 'var(--color-text-tertiary)', wordBreak: 'break-all' }}>
                  {key}
                </span>
                <span style={{ color: 'var(--color-text-secondary)', wordBreak: 'break-word' }}>
                  {typeof value === 'object' ? JSON.stringify(value) : String(value)}
                </span>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}

export default function PendingBatchDetailDrawer({
  projectId,
  batchId,
  open,
  onClose,
  onOpenNode,
  onApprove,
  onReject,
  busy,
  canReview = true,
  fallback,
}: PendingBatchDetailDrawerProps) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['knowledge-batch', projectId, batchId],
    queryFn: () => getKnowledgeBatch(projectId, batchId!),
    enabled: open && !!batchId,
  });
  const batch = data ? { ...(fallback ?? {}), ...data } : fallback ?? null;
  const items = batch?.items ?? [];
  const refLabels: Record<string, string> = {};
  items.forEach((item, idx) => {
    if (item.item_type !== 'node') return;
    const payload = item.payload ?? {};
    const refKey = typeof payload.ref === 'string' && payload.ref ? payload.ref : `item-${idx}`;
    const label = typeof payload.title === 'string' && payload.title.trim()
      ? payload.title.trim()
      : getKnowledgeTypeLabel(item.entity_type);
    refLabels[refKey] = label;
  });
  Object.entries(batch?.targets ?? {}).forEach(([targetId, target]) => {
    const title = target && typeof target.title === 'string' ? target.title.trim() : '';
    if (title) refLabels[targetId] = title;
  });
  const conflictHint = batch?.conflict_hint;
  const conflictConfig = batchTypeConfig[batch?.batch_type ?? ''];
  const conflictCfg = { color: conflictConfig?.color ?? 'var(--color-text-tertiary)', label: conflictConfig?.label ?? getBatchTypeLabel(batch?.batch_type) };
  const analysisOrigin = isAnalysisOrigin(batch);
  const pending = batch?.status === 'pending_review';

  return (
    <Drawer
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
            批次详情
          </span>
          {batch && <StatusBadge status={batch.status} />}
        </div>
      }
      placement="right"
      width={640}
      open={open}
      onClose={onClose}
      footer={
        batch && pending && canReview ? (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8, flexWrap: 'wrap' }}>
            {analysisOrigin && <span style={{ marginRight: 'auto', fontSize: 'var(--text-xs)', color: 'var(--state-warning)' }}>分析来源候选必须人工审批</span>}
            <Button variant="danger" size="small" disabled={busy} icon={<XCircle size={13} />} onClick={() => onReject?.(batch)}>拒绝</Button>
            <Button variant="primary" size="small" disabled={busy} icon={<CheckCircle2 size={13} />} onClick={() => onApprove?.(batch)}>通过并入库</Button>
          </div>
        ) : null
      }
    >
      {isLoading && !fallback ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
          <Spin />
        </div>
      ) : isError && !batch ? (
        <div style={{ padding: '40px 0', textAlign: 'center', color: 'var(--color-text-secondary)' }}>
          <p>加载批次详情失败</p>
          <Button variant="ghost" size="small" onClick={() => void refetch()}>
            重试
          </Button>
        </div>
      ) : !batch ? null : (
        <div>
          <div style={{ marginBottom: 14 }}>
            <h2 style={{ margin: '0 0 8px 0', fontSize: 17, fontWeight: 600, color: 'var(--color-text-primary)', wordBreak: 'break-word' }}>
              {batch.title || '知识候选批次'}
            </h2>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              <StatusTag color={conflictCfg.color} bg="var(--color-bg-secondary)" label={conflictCfg.label} size="small" />
              {(batch.entity_types ?? []).map((type) => (
                <span
                  key={type}
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--color-text-secondary)',
                    border: '1px solid var(--color-border)',
                    borderRadius: 9999,
                    padding: '1px 8px',
                  }}
                >
                  {getKnowledgeTypeLabel(type)}
                </span>
              ))}
              {analysisOrigin && (
                <span
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--state-warning)',
                    background: 'var(--state-warning-bg)',
                    borderRadius: 9999,
                    padding: '1px 8px',
                  }}
                >
                  分析来源 · 需人工审批
                </span>
              )}
              {batch.conflict?.has_conflict && (
                <span
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--state-warning)',
                    background: 'var(--state-warning-bg)',
                    borderRadius: 9999,
                    padding: '1px 8px',
                  }}
                >
                  冲突 {batch.conflict.conflicting_count}
                </span>
              )}
              {batch.duplicates?.exact_content_pending && (
                <span
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--state-error)',
                    background: 'var(--state-error-bg)',
                    borderRadius: 9999,
                    padding: '1px 8px',
                  }}
                >
                  重复内容
                </span>
              )}
              {batch.duplicates?.same_title_approved && (
                <span
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--state-warning)',
                    background: 'var(--state-warning-bg)',
                    borderRadius: 9999,
                    padding: '1px 8px',
                  }}
                >
                  同名已入库
                </span>
              )}
            </div>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
              gap: '8px 14px',
              padding: '12px 0',
              borderTop: '1px solid var(--color-divider)',
              borderBottom: '1px solid var(--color-divider)',
              marginBottom: 18,
              fontSize: 'var(--text-xs)',
              color: 'var(--color-text-secondary)',
            }}
          >
            <div>
              <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>提交人</div>
              <div>{batch.submitted_by_name || batch.submitted_by || '—'}</div>
            </div>
            <div>
              <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>提交时间</div>
              <div>{formatDateTime(batch.submitted_at)}</div>
            </div>
            <div>
              <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>候选数量</div>
              <div>{batch.item_count ?? items.length} 项</div>
            </div>
            <div>
              <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>操作幂等键</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <code className="mono" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={batch.operation_id ?? ''}>
                  {batch.operation_id ? truncateId(batch.operation_id, 28) : '—'}
                </code>
                {batch.operation_id && (
                  <button
                    type="button"
                    className="knowledge-icon-btn"
                    title="复制操作幂等键"
                    onClick={() => {
                      void navigator.clipboard?.writeText(batch.operation_id ?? '');
                    }}
                  >
                    <Copy size={11} />
                  </button>
                )}
              </div>
            </div>
            {batch.reviewed_by && (
              <div>
                <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>审核人</div>
                <div>{batch.reviewed_by_name || batch.reviewed_by}</div>
              </div>
            )}
            {batch.reviewed_at && (
              <div>
                <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>审核时间</div>
                <div>{formatDateTime(batch.reviewed_at)}</div>
              </div>
            )}
            {batch.review_comment && (
              <div style={{ gridColumn: '1 / -1' }}>
                <div style={{ color: 'var(--color-text-quaternary)', marginBottom: 2 }}>审核意见</div>
                <div>{batch.review_comment}</div>
              </div>
            )}
          </div>

          {batch.summary && (
            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                <FileText size={12} /> 摘要
              </div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.6 }}>
                {batch.summary}
              </div>
            </div>
          )}

          {conflictHint && Object.keys(conflictHint).length > 0 && (
            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                <AlertTriangle size={12} /> 冲突检测提示
              </div>
              <div style={{ padding: '10px 12px', background: 'var(--state-warning-bg)', border: '1px solid var(--state-warning-border)', borderRadius: 'var(--radius-md)', display: 'flex', flexDirection: 'column', gap: 6 }}>
                {Object.entries(conflictHint).map(([key, value]) => {
                  const labelMap: Record<string, string> = {
                    has_conflict: '是否存在冲突',
                    conflicting_count: '冲突数量',
                    conflicts: '冲突项',
                    reasons: '冲突原因',
                    reason: '冲突原因',
                    checked_at: '检查时间',
                    matches: '匹配项',
                    message: '说明',
                    summary: '摘要',
                  };
                  const isBool = typeof value === 'boolean';
                  const rendered = isBool ? (value ? '是' : '否') : Array.isArray(value)
                    ? value.map((item, idx) => (
                        <div key={idx} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', padding: '3px 0' }}>
                          {typeof item === 'object' && item !== null
                            ? Object.entries(item as Record<string, unknown>).map(([k, v]) => `${k}：${typeof v === 'object' ? JSON.stringify(v) : String(v)}`).join(' · ')
                            : String(item)}
                        </div>
                      ))
                    : typeof value === 'object' && value !== null
                      ? Object.entries(value as Record<string, unknown>).map(([k, v]) => `${k}：${typeof v === 'object' ? JSON.stringify(v) : String(v)}`).join(' · ')
                      : String(value ?? '—');
                  return (
                    <div key={key} style={{ display: 'grid', gridTemplateColumns: '96px minmax(0, 1fr)', gap: 8, fontSize: 'var(--text-xs)' }}>
                      <span style={{ color: 'var(--color-text-tertiary)' }}>{labelMap[key] ?? key}</span>
                      <span style={{ color: 'var(--color-text-primary)', wordBreak: 'break-word' }}>{rendered}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div style={sectionStyle}>
            <div style={sectionTitleStyle}>
              <Layers size={12} /> 候选内容 ({items.length})
            </div>
            {isLoading && items.length === 0 ? (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>加载候选项...</div>
            ) : items.length === 0 ? (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无候选项明细</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {items.map((item) => (
                  <ItemCard key={item.id} item={item} onOpenNode={onOpenNode} refLabels={refLabels} />
                ))}
              </div>
            )}
          </div>

          {!pending && (
            <div className="knowledge-hint-bar" style={{ marginTop: 8 }}>
              <GitBranch size={14} style={{ color: 'var(--color-text-tertiary)', flexShrink: 0 }} />
              <span>该批次已处理完成，仅展示历史记录。</span>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
