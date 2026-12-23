import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Empty, Input, Modal, Spin, message } from 'antd';
import { useParams } from 'react-router-dom';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  Eye,
  Search,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  approveKnowledgeBatch,
  getPendingKnowledge,
  processKnowledgeBatches,
  rejectKnowledgeBatch,
  type PendingKnowledgeBatch,
} from '@/api/knowledge';
import PendingBatchDetailDrawer, { isAnalysisOrigin } from '@/components/knowledge/PendingBatchDetailDrawer';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import { batchTypeConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatTimeAgo, truncateId } from '@/utils/format';
import { getBatchTypeLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

function batchEntityLabel(type: string): string {
  if (knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig]) {
    return getKnowledgeTypeLabel(type);
  }
  return type;
}

export default function KnowledgePendingPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const canReview = capabilities.canReview;
  const [batchTypeFilter, setBatchTypeFilter] = useState('');
  const [keyword, setKeyword] = useState('');
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [detailBatch, setDetailBatch] = useState<PendingKnowledgeBatch | null>(null);
  const [nodeId, setNodeId] = useState<string | null>(null);
  const [rejectTarget, setRejectTarget] = useState<{ ids: string[] } | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());

  const pendingQuery = useQuery({
    queryKey: ['knowledge-pending', projectId],
    queryFn: () => getPendingKnowledge(projectId, { limit: 100 }),
    enabled: !!projectId,
  });

  const batches = useMemo(() => pendingQuery.data?.batches ?? [], [pendingQuery.data]);
  const summary = pendingQuery.data?.summary ?? {};
  const pendingTotal = Number(summary.pending_total ?? pendingQuery.data?.total ?? batches.length);

  const batchTypeOptions = useMemo(() => {
    const set = new Set<string>(Object.keys(batchTypeConfig));
    for (const b of batches) set.add(b.batch_type);
    return Array.from(set);
  }, [batches]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return batches.filter((batch) => {
      if (batchTypeFilter && batch.batch_type !== batchTypeFilter) return false;
      if (!kw) return true;
      const haystack = [
        batch.title ?? '',
        batch.summary ?? '',
        batch.submitted_by ?? '',
        batch.operation_id ?? '',
        ...(batch.entity_types ?? []),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(kw);
    });
  }, [batches, batchTypeFilter, keyword]);

  const allVisibleSelected =
    filtered.length > 0 && filtered.every((b) => selectedIds.has(b.batch_id));
  const someSelected = filtered.some((b) => selectedIds.has(b.batch_id)) && !allVisibleSelected;

  const invalidate = () => invalidateProjectKnowledge(queryClient, projectId);

  const approveMutation = useMutation({
    mutationFn: (batchId: string) => approveKnowledgeBatch(projectId, batchId),
    onSuccess: () => {
      message.success('已审批通过并写入知识库');
      invalidate();
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '审批失败，请稍后重试')),
  });

  const autoMutation = useMutation({
    mutationFn: (batchId: string) =>
      processKnowledgeBatches(projectId, { action: 'auto', batch_ids: [batchId] }),
    onSuccess: (res) => {
      const first = (res.items as Array<Record<string, unknown>> | undefined)?.[0] ?? {};
      if (first.status === 'error') {
        message.error(String(first.error ?? '自动判定被拒绝，请人工审批'));
      } else {
        const decision = String(first.decision ?? '');
        message.success(
          decision === 'needs_human_review'
            ? '自动判定发现冲突，仍保留在待审队列'
            : decision === 'auto_approved'
              ? '自动判定通过并已入库'
              : '自动判定已完成',
        );
      }
      invalidate();
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '自动判定失败，请稍后重试')),
  });

  const rejectSingleMutation = useMutation({
    mutationFn: (payload: { batchId: string; reason: string }) =>
      rejectKnowledgeBatch(projectId, payload.batchId, payload.reason),
    onSuccess: () => {
      message.success('已拒绝该知识候选');
      setRejectTarget(null);
      setRejectReason('');
      invalidate();
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '拒绝失败，请稍后重试')),
  });

  const bulkMutation = useMutation({
    mutationFn: (payload: { action: 'approve' | 'reject'; ids: string[]; reason?: string }) =>
      processKnowledgeBatches(projectId, {
        action: payload.action,
        batch_ids: payload.ids,
        review_comment: payload.reason,
      }),
    onSuccess: (res, payload) => {
      const items = (res.items as Array<Record<string, unknown>> | undefined) ?? [];
      const errors = items.filter((item) => item.status === 'error');
      if (errors.length > 0) {
        message.warning(
          `${payload.action === 'approve' ? '批量通过' : '批量拒绝'}完成，${errors.length} 个批次失败：${String(errors[0].error ?? '')}`,
        );
      } else {
        message.success(
          `${payload.action === 'approve' ? '批量通过' : '批量拒绝'}成功，共 ${items.length || payload.ids.length} 个批次`,
        );
      }
      setSelectedIds(new Set());
      if (payload.action === 'reject') {
        setRejectTarget(null);
        setRejectReason('');
      }
      invalidate();
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '批量处理失败，请稍后重试')),
  });

  const busy =
    approveMutation.isPending ||
    autoMutation.isPending ||
    rejectSingleMutation.isPending ||
    bulkMutation.isPending;

  const toggleSelect = (batchId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(batchId)) next.delete(batchId);
      else next.add(batchId);
      return next;
    });
  };

  const toggleSelectAll = () => {
    setSelectedIds((prev) => {
      if (allVisibleSelected) return new Set();
      const next = new Set(prev);
      for (const batch of filtered) next.add(batch.batch_id);
      return next;
    });
  };

  const toggleExpand = (batchId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(batchId)) next.delete(batchId);
      else next.add(batchId);
      return next;
    });
  };

  const handleOpenDetail = (batch: PendingKnowledgeBatch) => {
    setDetailBatch(batch);
  };

  const handleApproveBulk = () => {
    if (!canReview) return;
    const ids = filtered.filter((b) => selectedIds.has(b.batch_id)).map((b) => b.batch_id);
    if (ids.length === 0) return;
    Modal.confirm({
      title: `确认批量通过 ${ids.length} 个批次？`,
      content: '通过后候选将写入知识库并生成对应节点/关系；分析来源候选只会由本操作人工确认后入库。',
      okText: '确认通过',
      cancelText: '取消',
      onOk: async () => {
        try {
          await bulkMutation.mutateAsync({ action: 'approve', ids });
        } catch {
          // 错误提示已由 mutation onError 统一展示
        }
      },
    });
  };

  const handleReject = (ids: string[]) => {
    if (!canReview || ids.length === 0) return;
    setRejectTarget({ ids });
    setRejectReason('');
  };

  const confirmReject = () => {
    if (!canReview || !rejectTarget) return;
    const reason = rejectReason.trim();
    if (!reason) {
      message.warning('请填写拒绝原因');
      return;
    }
    if (rejectTarget.ids.length === 1) {
      rejectSingleMutation.mutate({ batchId: rejectTarget.ids[0], reason });
    } else {
      bulkMutation.mutate({ action: 'reject', ids: rejectTarget.ids, reason });
    }
  };

  const selectedVisibleCount = filtered.filter((b) => selectedIds.has(b.batch_id)).length;

  if (pendingQuery.isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  if (pendingQuery.isError) {
    return (
      <div className="knowledge-panel" style={{ padding: '48px 0' }}>
        <Empty description="加载待审队列失败">
          <Button variant="primary" onClick={() => void pendingQuery.refetch()}>
            重试
          </Button>
        </Empty>
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
        <span className="knowledge-stat-pill">
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--state-warning)' }} />
          待审批次 {pendingTotal}
        </span>
        <span className="knowledge-stat-pill">
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--state-error)' }} />
          存在冲突 {Number(summary.conflict_pending ?? 0)}
        </span>
        <span className="knowledge-stat-pill">
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--state-warning)' }} />
          重复候选组 {Number(summary.duplicate_groups ?? 0)}
        </span>
        <span className="knowledge-stat-pill">
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--color-text-tertiary)' }} />
          同名已入库 {Number(summary.same_title_approved_batches ?? 0)}
        </span>
      </div>

      {!canReview && (
        <div className="knowledge-hint-bar" style={{ marginBottom: 12 }}>
          <ShieldCheck size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
          <span style={{ flex: 1 }}>
            当前项目角色无可用的审批操作，仅可查看待审批次与候选项详情。
          </span>
        </div>
      )}

      <div className="knowledge-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 320 }}>
            <Search
              size={14}
              style={{
                position: 'absolute',
                left: 10,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--color-text-tertiary)',
                pointerEvents: 'none',
              }}
            />
            <input
              type="text"
              value={keyword}
              onChange={(e) => {
                setKeyword(e.target.value);
                setSelectedIds(new Set());
              }}
              placeholder="搜索标题 / 提交人 / 幂等键..."
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
            />
          </div>
          <select
            value={batchTypeFilter}
            onChange={(e) => {
              setBatchTypeFilter(e.target.value);
              setSelectedIds(new Set());
            }}
            className="knowledge-select"
            aria-label="批次类型"
          >
            <option value="">全部批次类型</option>
            {batchTypeOptions.map((type) => (
              <option key={type} value={type}>
                {getBatchTypeLabel(type)}
              </option>
            ))}
          </select>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            共 {filtered.length} 个批次
          </span>
        </div>

        {canReview && filtered.length > 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
            <Checkbox
              checked={allVisibleSelected}
              indeterminate={someSelected}
              onChange={toggleSelectAll}
            >
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                全选当前筛选
              </span>
            </Checkbox>
            {selectedVisibleCount > 0 && (
              <>
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                  已选 {selectedVisibleCount} 项
                </span>
                <Button
                  variant="accent"
                  size="small"
                  icon={<CheckCircle2 size={13} />}
                  disabled={busy}
                  onClick={handleApproveBulk}
                >
                  批量通过
                </Button>
                <Button
                  variant="ghost"
                  size="small"
                  icon={<XCircle size={13} />}
                  disabled={busy}
                  onClick={() =>
                    handleReject(
                      filtered.filter((b) => selectedIds.has(b.batch_id)).map((b) => b.batch_id),
                    )
                  }
                >
                  批量拒绝
                </Button>
                <button
                  type="button"
                  className="knowledge-link-btn"
                  onClick={() => setSelectedIds(new Set())}
                >
                  取消选择
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {filtered.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty
            description={
              batches.length === 0
                ? '暂无待审知识候选，知识库已处理完毕'
                : '没有符合筛选条件的待审批次'
            }
          >
            {batches.length > 0 && (
              <Button
                variant="primary"
                onClick={() => {
                  setKeyword('');
                  setBatchTypeFilter('');
                }}
              >
                清除筛选
              </Button>
            )}
          </Empty>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {filtered.map((batch) => {
            const conflict = batch.conflict;
            const duplicates = batch.duplicates;
            const items = batch.items ?? [];
            const typeCfg = batchTypeConfig[batch.batch_type] ?? { color: '#6B7280', label: getBatchTypeLabel(batch.batch_type) };
            const analysisOrigin = isAnalysisOrigin(batch);
            const selected = selectedIds.has(batch.batch_id);
            const expanded = expandedIds.has(batch.batch_id);
            return (
              <div
                key={batch.batch_id}
                className={`knowledge-pending-card${selected ? ' selected' : ''}`}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                  {canReview && (
                    <div style={{ paddingTop: 2 }}>
                      <Checkbox
                        checked={selected}
                        onChange={() => toggleSelect(batch.batch_id)}
                        aria-label={`选择批次 ${batch.title ?? batch.batch_id}`}
                      />
                    </div>
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, justifyContent: 'space-between', flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        onClick={() => handleOpenDetail(batch)}
                        style={{
                          background: 'transparent',
                          border: 'none',
                          padding: 0,
                          cursor: 'pointer',
                          textAlign: 'left',
                          fontSize: 'var(--text-sm)',
                          fontWeight: 600,
                          color: 'var(--color-text-primary)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          maxWidth: '100%',
                        }}
                      >
                        {batch.title || '知识候选批次'}
                      </button>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        {conflict?.has_conflict && (
                          <span className="knowledge-badge warning">
                            <AlertTriangle size={11} /> 冲突 {conflict.conflicting_count}
                          </span>
                        )}
                        {duplicates?.exact_content_pending && (
                          <span className="knowledge-badge error">重复内容</span>
                        )}
                        {duplicates?.same_title_approved && (
                          <span className="knowledge-badge warning">同名已入库</span>
                        )}
                        {analysisOrigin && (
                          <span className="knowledge-badge warning">分析来源 · 需人工审批</span>
                        )}
                      </div>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 500,
                          color: typeCfg.color,
                          background: `${typeCfg.color}14`,
                          borderRadius: 4,
                          padding: '1px 6px',
                        }}
                      >
                        {typeCfg.label}
                      </span>
                      {(batch.entity_types ?? []).map((type) => (
                        <span
                          key={type}
                          style={{
                            fontSize: 11,
                            color: 'var(--color-text-secondary)',
                            border: '1px solid var(--color-border-light)',
                            borderRadius: 9999,
                            padding: '1px 7px',
                          }}
                        >
                          {batchEntityLabel(type)}
                        </span>
                      ))}
                      <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>
                        {batch.item_count ?? items.length} 项
                      </span>
                      {batch.submitted_by && (
                        <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>
                          · 提交人 {batch.submitted_by}
                        </span>
                      )}
                      {batch.submitted_at && (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3, fontSize: 11, color: 'var(--color-text-quaternary)' }}>
                          <Clock3 size={11} /> {formatTimeAgo(batch.submitted_at)}
                        </span>
                      )}
                      {batch.operation_id && (
                        <code className="mono" style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }} title={batch.operation_id}>
                          {truncateId(batch.operation_id, 24)}
                        </code>
                      )}
                    </div>

                    {batch.summary && (
                      <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>
                        {batch.summary}
                      </div>
                    )}

                    {items.length > 0 && (
                      <div style={{ marginTop: 6 }}>
                        <button
                          type="button"
                          className="knowledge-link-btn"
                          onClick={() => toggleExpand(batch.batch_id)}
                        >
                          {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                          {expanded ? '收起候选项' : `查看候选项 (${items.length})`}
                        </button>
                        {expanded && (
                          <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                            {items.map((item) => (
                              <div
                                key={item.id}
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: 6,
                                  fontSize: 'var(--text-xs)',
                                  color: 'var(--color-text-tertiary)',
                                  background: 'var(--color-bg)',
                                  borderRadius: 5,
                                  padding: '4px 8px',
                                }}
                              >
                                <span
                                  style={{
                                    fontSize: 10,
                                    color: item.action === 'create' ? '#16A34A' : item.action === 'update' ? '#2563EB' : '#DC2626',
                                    flexShrink: 0,
                                  }}
                                >
                                  {item.action === 'create' ? '新建' : item.action === 'update' ? '更新' : '删除'}
                                </span>
                                <span style={{ flexShrink: 0 }}>{batchEntityLabel(item.entity_type)}</span>
                                <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--color-text-secondary)' }}>
                                  {String(item.payload?.title ?? item.payload?.node_id ?? item.payload?.from_ref ?? '')}
                                </span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                    <Button variant="ghost" size="small" icon={<Eye size={13} />} onClick={() => handleOpenDetail(batch)}>
                      详情
                    </Button>
                    {canReview && (
                      <>
                        <Button
                          variant="ghost"
                          size="small"
                          icon={<Sparkles size={13} />}
                          disabled={busy || analysisOrigin}
                          title={analysisOrigin ? '分析来源候选必须人工审批，不能自动判定' : undefined}
                          onClick={() => autoMutation.mutate(batch.batch_id)}
                        >
                          自动判定
                        </Button>
                        <Button
                          variant="ghost"
                          size="small"
                          icon={<XCircle size={13} />}
                          disabled={busy}
                          onClick={() => handleReject([batch.batch_id])}
                        >
                          拒绝
                        </Button>
                        <Button
                          variant="accent"
                          size="small"
                          icon={<CheckCircle2 size={13} />}
                          disabled={busy}
                          onClick={() => approveMutation.mutate(batch.batch_id)}
                        >
                          通过
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="knowledge-hint-bar" style={{ marginTop: 16 }}>
        <ShieldCheck size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1 }}>
          分析来源候选默认进入人工审批，不能自动通过；冲突项不会静默覆盖已有知识，确认替代请使用 supersedes 关系。批量操作请先勾选批次并确认。
        </span>
      </div>

      <PendingBatchDetailDrawer
        projectId={projectId}
        batchId={detailBatch?.batch_id ?? null}
        open={detailBatch !== null}
        fallback={detailBatch}
        onClose={() => setDetailBatch(null)}
        busy={busy}
        canReview={canReview}
        onOpenNode={(id) => setNodeId(id)}
        onApprove={(batch) => approveMutation.mutate(batch.batch_id)}
        onReject={(batch) => handleReject([batch.batch_id])}
        onAuto={(batch) => autoMutation.mutate(batch.batch_id)}
      />

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={nodeId}
        open={nodeId !== null}
        onClose={() => setNodeId(null)}
        onSelectNode={(id) => setNodeId(id)}
      />

      <Modal
        title={rejectTarget && rejectTarget.ids.length > 1 ? `批量拒绝 ${rejectTarget.ids.length} 个批次` : '拒绝知识候选'}
        open={rejectTarget !== null}
        okText="确认拒绝"
        cancelText="取消"
        okButtonProps={{ danger: true, loading: rejectSingleMutation.isPending || bulkMutation.isPending }}
        onCancel={() => {
          setRejectTarget(null);
          setRejectReason('');
        }}
        onOk={confirmReject}
      >
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginBottom: 8 }}>
          拒绝原因会写入审计记录与 review_comment：
        </div>
        <Input.TextArea
          rows={3}
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
          placeholder="例如：证据不足 / 与已有知识冲突 / 内容重复"
        />
      </Modal>
    </div>
  );
}
