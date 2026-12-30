import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Modal, message } from 'antd';
import { CheckCircle2, ChevronLeft, ChevronRight, Eye, RefreshCw, Search } from 'lucide-react';
import {
  approveKnowledgeBatch,
  getPendingKnowledge,
  processKnowledgeBatches,
  rejectKnowledgeBatch,
  type PendingKnowledgeBatch,
} from '@/api/knowledge';
import PendingBatchDetailDrawer, { isAnalysisOrigin } from '@/components/knowledge/PendingBatchDetailDrawer';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import { usePermission } from '@/hooks/usePermission';
import { batchTypeConfig, batchStatusConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatTimeAgo } from '@/utils/format';
import { getBatchTypeLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';

const PAGE_SIZE = 20;

function batchEntityLabel(type: string): string {
  return knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig] ? getKnowledgeTypeLabel(type) : type;
}

export default function KnowledgePendingPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const canReview = perm.canReview;
  const [searchParams, setSearchParams] = useSearchParams();
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);
  const batchTypeFilter = searchParams.get('type') ?? '';
  const q = searchParams.get('q') ?? '';
  const [searchInput, setSearchInput] = useState(q);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [detailBatch, setDetailBatch] = useState<PendingKnowledgeBatch | null>(null);
  const [approveTarget, setApproveTarget] = useState<PendingKnowledgeBatch | null>(null);
  const [bulkTarget, setBulkTarget] = useState<{ action: 'approve' | 'reject'; ids: string[] } | null>(null);
  const [rejectTarget, setRejectTarget] = useState<{ ids: string[] } | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [rejectError, setRejectError] = useState('');

  useEffect(() => { setSearchInput(q); }, [q]);
  useEffect(() => { setSelectedIds(new Set()); }, [page, batchTypeFilter]);

  const updateParams = (updates: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    Object.entries(updates).forEach(([key, value]) => { if (value == null || value === '') next.delete(key); else next.set(key, value); });
    setSearchParams(next, { replace: true });
  };

  const pendingQuery = useQuery({
    queryKey: ['knowledge-pending', projectId, page, batchTypeFilter],
    queryFn: () => getPendingKnowledge(projectId, { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE, batch_type: batchTypeFilter || undefined }),
    enabled: !!projectId,
    placeholderData: (prev) => prev,
    retry: false,
  });

  const batches = useMemo(() => pendingQuery.data?.batches ?? [], [pendingQuery.data]);
  const summary = pendingQuery.data?.summary ?? {};
  const pendingTotal = Number(pendingQuery.data?.total ?? summary.pending_total ?? batches.length);
  const totalPages = Math.max(1, Math.ceil(pendingTotal / PAGE_SIZE));
  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase();
    if (!kw) return batches;
    return batches.filter((b) => `${b.title ?? ''} ${b.summary ?? ''} ${b.submitted_by_name ?? ''} ${b.submitted_by ?? ''} ${b.operation_id ?? ''} ${(b.entity_types ?? []).join(' ')}`.toLowerCase().includes(kw));
  }, [batches, q]);
  const conflictCount = batches.filter((b) => b.conflict?.has_conflict).length;
  const allVisibleSelected = filtered.length > 0 && filtered.every((b) => selectedIds.has(b.batch_id));
  const someSelected = filtered.some((b) => selectedIds.has(b.batch_id)) && !allVisibleSelected;

  const invalidate = () => {
    invalidateProjectKnowledge(queryClient, projectId);
    void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
  };

  const approveMutation = useMutation({
    mutationFn: (batchId: string) => approveKnowledgeBatch(projectId, batchId),
    onSuccess: () => { message.success('已审批通过并写入知识库'); setApproveTarget(null); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '审批失败，请稍后重试')),
  });
  const rejectMutation = useMutation({
    mutationFn: (payload: { batchId: string; reason: string }) => rejectKnowledgeBatch(projectId, payload.batchId, payload.reason),
    onSuccess: () => { message.success('已拒绝该知识候选'); setRejectTarget(null); setRejectReason(''); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '拒绝失败，请稍后重试')),
  });
  const bulkMutation = useMutation({
    mutationFn: (payload: { action: 'approve' | 'reject'; ids: string[]; reason?: string }) => processKnowledgeBatches(projectId, { action: payload.action, batch_ids: payload.ids, review_comment: payload.reason }),
    onSuccess: (res, payload) => {
      const items = (res.items as Array<Record<string, unknown>> | undefined) ?? [];
      const errors = items.filter((item) => item.status === 'error');
      if (errors.length > 0) message.warning(`批量处理完成，${errors.length} 个批次失败：${String(errors[0].error ?? '')}`);
      else message.success(`批量${payload.action === 'approve' ? '通过' : '拒绝'}成功，共 ${items.length || payload.ids.length} 个批次`);
      setSelectedIds(new Set());
      setBulkTarget(null);
      setRejectTarget(null);
      setRejectReason('');
      invalidate();
    },
    onError: (err) => message.error(extractErrorMessage(err, '批量处理失败')),
  });
  const busy = approveMutation.isPending || rejectMutation.isPending || bulkMutation.isPending;

  const toggleSelect = (id: string) => setSelectedIds((prev) => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const toggleSelectAll = () => setSelectedIds((prev) => {
    if (allVisibleSelected) return new Set();
    const next = new Set(prev);
    for (const batch of filtered) next.add(batch.batch_id);
    return next;
  });

  const openReject = (ids: string[]) => {
    if (!canReview || ids.length === 0) return;
    setBulkTarget(null);
    setRejectTarget({ ids });
    setRejectReason('');
    setRejectError('');
  };
  const confirmReject = () => {
    if (!rejectTarget) return;
    if (!rejectReason.trim()) { setRejectError('请填写拒绝原因'); return; }
    if (rejectTarget.ids.length === 1) rejectMutation.mutate({ batchId: rejectTarget.ids[0], reason: rejectReason.trim() });
    else bulkMutation.mutate({ action: 'reject', ids: rejectTarget.ids, reason: rejectReason.trim() });
  };

  const openDetail = (batch: PendingKnowledgeBatch) => setDetailBatch(batch);

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded ? (
        <PageHeader
          level={2}
          title="待审批"
          subtitle={`${pendingTotal} 个待审批批次 · 本页冲突 ${conflictCount} 个`}
          actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void pendingQuery.refetch(); }} loading={pendingQuery.isFetching}>刷新</Button>}
        />
      ) : (
        <div className="rr-toolbar" style={{ marginBottom: 8 }}>
          <span className="rr-muted">{pendingTotal} 个待审批批次 · 本页冲突 {conflictCount} 个</span>
          <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void pendingQuery.refetch(); }} loading={pendingQuery.isFetching} style={{ marginLeft: 'auto' }}>刷新</Button>
        </div>
      )}

      {!canReview && <div className="rr-banner info" role="status">当前项目角色无可用的审批操作，仅可查看候选详情；审批需项目管理员或 PM 角色。</div>}

      {canReview && (
        <div className="rr-filter-bar">
          <div className="rr-toolbar">
            <Checkbox indeterminate={someSelected} checked={allVisibleSelected} onChange={toggleSelectAll}>全选本页</Checkbox>
            <select className="knowledge-select" aria-label="按批次类型筛选" value={batchTypeFilter} onChange={(e) => updateParams({ type: e.target.value, page: null })}>
              <option value="">全部批次类型</option>
              {Object.entries(batchTypeConfig).map(([key, cfg]) => <option key={key} value={key}>{cfg.label}</option>)}
            </select>
            <div style={{ position: 'relative', flex: '1 1 200px', maxWidth: 320 }}>
              <Search size={14} style={{ position: 'absolute', left: 9, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
              <input className="knowledge-input" style={{ width: '100%', paddingLeft: 28 }} placeholder="搜索标题、提交人或批次…" value={searchInput} onChange={(e) => { setSearchInput(e.target.value); updateParams({ q: e.target.value, page: null }); }} aria-label="搜索待审批批次" />
            </div>
            {(batchTypeFilter || q) && <Button variant="secondary" size="sm" onClick={() => { setSearchInput(''); updateParams({ type: null, q: null, page: null }); }}>清除筛选</Button>}
            <span className="rr-muted" style={{ marginLeft: 'auto' }}>共 {filtered.length} 条 / 第 {page}/{totalPages} 页</span>
          </div>
          {selectedIds.size > 0 && (
            <div role="status" style={{ position: 'sticky', top: 0, zIndex: 5, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '8px 10px', borderRadius: 'var(--radius-md)', background: 'var(--rr-accent-bg)', border: '1px solid var(--rr-accent-border)' }}>
              <strong style={{ fontSize: 'var(--text-sm)' }}>已选择 {selectedIds.size} 个批次</strong>
              <span style={{ marginLeft: 'auto' }} />
              <Button variant="primary" size="sm" disabled={busy} onClick={() => setBulkTarget({ action: 'approve', ids: Array.from(selectedIds) })}>批量通过 ({selectedIds.size})</Button>
              <Button variant="danger" size="sm" disabled={busy} onClick={() => openReject(Array.from(selectedIds))}>批量拒绝 ({selectedIds.size})</Button>
              <Button variant="ghost" size="sm" onClick={() => setSelectedIds(new Set())}>取消选择</Button>
            </div>
          )}
        </div>
      )}

      {pendingQuery.isLoading && !pendingQuery.data ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>{Array.from({ length: 4 }).map((_, i) => <div key={i} className="rr-skeleton rr-skeleton-block" style={{ height: 86 }} />)}</div>
      ) : pendingQuery.isError ? (
        <div className="rr-panel"><ErrorState title="待审批列表加载失败" description="暂时无法获取待审批批次，请稍后重试。" onRetry={() => void pendingQuery.refetch()} /></div>
      ) : batches.length === 0 ? (
        <div className="rr-panel">
          <EmptyState icon={<CheckCircle2 size={22} />} title="暂无待审候选" description="当前没有需要人工审批的知识候选批次。" actions={<Link to={`/projects/${projectId}/cognition/knowledge`}><Button variant="primary">查看知识资产</Button></Link>} />
        </div>
      ) : filtered.length === 0 ? (
        <div className="rr-panel">
          <EmptyState icon={<Search size={22} />} title="当前页没有匹配的待审批批次" description="可清除搜索或切换批次类型筛选。" actions={<Button variant="secondary" onClick={() => { setSearchInput(''); updateParams({ type: null, q: null, page: null }); }}>清除筛选</Button>} />
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {filtered.map((batch) => {
            const statusCfg = batchStatusConfig[batch.status] ?? { label: batch.status, tone: 'neutral' as const };
            const analysisOrigin = isAnalysisOrigin(batch);
            const selected = selectedIds.has(batch.batch_id);
            return (
              <article key={batch.batch_id} className={`rr-panel${selected ? ' knowledge-pending-card selected' : ''}`} style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                {canReview && <Checkbox checked={selected} onChange={() => toggleSelect(batch.batch_id)} aria-label={`选择批次 ${batch.title ?? batch.batch_id}`} style={{ marginTop: 2 }} />}
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <StatusBadge label={getBatchTypeLabel(batch.batch_type)} tone={analysisOrigin ? 'accent' : 'info'} size="small" />
                    <StatusBadge label={statusCfg.label} tone={statusCfg.tone} size="small" />
                    {(batch.entity_types ?? []).slice(0, 3).map((t) => <StatusBadge key={t} label={batchEntityLabel(t)} tone="neutral" size="small" />)}
                    {batch.conflict?.has_conflict && <StatusBadge label={`冲突 ${batch.conflict.conflicting_count}`} tone="warning" size="small" />}
                    {batch.duplicates?.exact_content_pending && <StatusBadge label="重复内容" tone="error" size="small" />}
                    {batch.duplicates?.same_title_approved && <StatusBadge label="同名已入库" tone="warning" size="small" />}
                    {analysisOrigin && <StatusBadge label="分析来源 · 需人工审批" tone="warning" size="small" />}
                  </div>
                  <button type="button" onClick={() => openDetail(batch)} style={{ display: 'block', textAlign: 'left', border: 'none', background: 'transparent', padding: 0, marginTop: 6, cursor: 'pointer', fontFamily: 'inherit', width: '100%' }}>
                    <span className="rr-clamp-2" style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', lineHeight: 1.45 }}>{batch.title || '知识候选批次'}</span>
                  </button>
                  {batch.summary && <div className="rr-clamp-2" style={{ marginTop: 4, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>{batch.summary}</div>}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                    <span>{batch.submitted_by_name || batch.submitted_by || '系统提交'}</span>
                    <span title={formatDateTime(batch.submitted_at)}>{batch.submitted_at ? formatTimeAgo(batch.submitted_at) : '—'}</span>
                    <span>{batch.item_count ?? batch.items?.length ?? 0} 个候选项</span>
                  </div>
                </div>
                <Button variant="secondary" size="sm" icon={<Eye size={13} />} onClick={() => openDetail(batch)} style={{ flexShrink: 0 }}>{canReview ? '查看并审批' : '查看详情'}</Button>
              </article>
            );
          })}
        </div>
      )}

      {totalPages > 1 && (
        <div className="knowledge-pagination">
          <button type="button" className="knowledge-page-btn" disabled={page <= 1} onClick={() => updateParams({ page: page - 1 <= 1 ? null : String(page - 1) })}><ChevronLeft size={14} /> 上一页</button>
          <span className="knowledge-page-info">第 {page} / {totalPages} 页</span>
          <button type="button" className="knowledge-page-btn" disabled={page >= totalPages} onClick={() => updateParams({ page: String(page + 1) })}>下一页 <ChevronRight size={14} /></button>
        </div>
      )}

      <PendingBatchDetailDrawer
        projectId={projectId}
        batchId={detailBatch?.batch_id ?? null}
        open={!!detailBatch}
        onClose={() => setDetailBatch(null)}
        fallback={detailBatch}
        canReview={canReview}
        busy={busy}
        onApprove={(batch) => setApproveTarget(batch)}
        onReject={(batch) => openReject([batch.batch_id])}
      />

      <ConfirmDialog
        open={!!approveTarget}
        title={`确认通过批次「${approveTarget?.title || approveTarget?.batch_id || ''}」？`}
        description="通过后候选将写入知识库并生成对应节点或关系；分析来源候选只会由人工确认后入库。"
        impact="写入后将影响项目认知与后续分析引用。"
        confirmText="确认通过并入库"
        loading={approveMutation.isPending}
        onCancel={() => setApproveTarget(null)}
        onConfirm={() => { if (approveTarget) approveMutation.mutate(approveTarget.batch_id); }}
      />
      <ConfirmDialog
        open={!!bulkTarget}
        title={`确认批量通过 ${bulkTarget?.ids.length ?? 0} 个批次？`}
        description="通过后所选批次的候选将写入知识库并生成对应节点或关系。"
        impact="请确认所选批次均已完成核对。"
        confirmText={`确认通过 ${bulkTarget?.ids.length ?? 0} 个批次`}
        loading={bulkMutation.isPending}
        onCancel={() => setBulkTarget(null)}
        onConfirm={() => { if (bulkTarget) bulkMutation.mutate(bulkTarget); }}
      />
      <Modal open={!!rejectTarget} title={rejectTarget && rejectTarget.ids.length > 1 ? `拒绝 ${rejectTarget.ids.length} 个批次` : '拒绝知识候选'} okText="确认拒绝" cancelText="取消" okButtonProps={{ danger: true, loading: rejectMutation.isPending || bulkMutation.isPending, disabled: rejectMutation.isPending || bulkMutation.isPending }} onCancel={() => { setRejectTarget(null); setRejectError(''); }} onOk={confirmReject}>
        <FormField label="拒绝原因" required error={rejectError} htmlFor="pending-reject-reason">
          <textarea id="pending-reject-reason" className="knowledge-input" style={{ width: '100%', height: 100, padding: '8px 10px', resize: 'vertical' }} value={rejectReason} onChange={(e) => { setRejectReason(e.target.value); setRejectError(''); }} placeholder="请说明拒绝原因，便于提交人修正后重新提交…" aria-invalid={!!rejectError} />
        </FormField>
      </Modal>
    </div>
  );
}
