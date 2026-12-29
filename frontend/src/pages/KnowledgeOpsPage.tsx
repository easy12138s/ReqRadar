import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Clock3, GitBranch, LockKeyhole, RefreshCw, Search, Trash2, Wrench } from 'lucide-react';
import {
  cleanupKnowledgeOutbox,
  createKnowledgeReindex,
  getKnowledgeOutboxStats,
  getKnowledgeOverview,
  getKnowledgeReindexTasks,
  getProjectKnowledge,
  listKnowledgeOutbox,
  requeueKnowledgeOutbox,
} from '@/api/knowledge';
import type { KnowledgeEntry, KnowledgeOutboxItem, KnowledgeReindexTask } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import JsonViewer from '@/components/ui/JsonViewer';
import TaskStatusBadge from '@/components/ui/TaskStatusBadge';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatNumber, formatTimeAgo, shortId } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';

const OUTBOX_STATUS: Record<string, { label: string; tone: 'success' | 'warning' | 'error' | 'info' | 'neutral' }> = {
  pending: { label: '待投递', tone: 'warning' },
  processing: { label: '投递中', tone: 'accent' as never },
  delivered: { label: '已送达', tone: 'success' },
  dead_letter: { label: '死信', tone: 'error' },
};

export default function KnowledgeOpsPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const isAdmin = perm.isGlobalAdmin;
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedNodeId = searchParams.get('node');
  const [orphanKeyword, setOrphanKeyword] = useState('');
  const [orphanLimit, setOrphanLimit] = useState(20);
  const [outboxStatus, setOutboxStatus] = useState('');
  const [reindexConfirm, setReindexConfirm] = useState(false);
  const [cleanupConfirm, setCleanupConfirm] = useState(false);
  const [requeueTarget, setRequeueTarget] = useState<KnowledgeOutboxItem | null>(null);
  const prevRunningRef = useRef(false);

  const overviewQuery = useQuery({ queryKey: ['knowledge-overview', projectId], queryFn: () => getKnowledgeOverview(projectId), enabled: !!projectId && perm.canManage, retry: false });
  const knowledgeQuery = useQuery({ queryKey: ['knowledge', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 200 }), enabled: !!projectId && perm.canManage, retry: false });
  const reindexQuery = useQuery({
    queryKey: ['knowledge-reindex', projectId],
    queryFn: () => getKnowledgeReindexTasks(projectId, { limit: 20 }),
    enabled: !!projectId && perm.canManage,
    retry: false,
    refetchInterval: (q) => {
      const items = q.state.data?.items ?? [];
      return items.some((t) => t.status === 'pending' || t.status === 'running') ? 3000 : false;
    },
  });
  const outboxStatsQuery = useQuery({ queryKey: ['knowledge-outbox', 'stats', projectId], queryFn: () => getKnowledgeOutboxStats(projectId), enabled: isAdmin && !!projectId, refetchInterval: 15_000 });
  const outboxListQuery = useQuery({
    queryKey: ['knowledge-outbox', 'list', projectId, outboxStatus],
    queryFn: () => listKnowledgeOutbox({ project_id: projectId, status: outboxStatus || undefined, limit: 20 }),
    enabled: isAdmin && !!projectId,
    refetchInterval: 15_000,
  });

  const nodeMap = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const item of knowledgeQuery.data?.items ?? []) map.set(item.knowledge_id ?? item.id ?? '', item);
    return map;
  }, [knowledgeQuery.data]);
  const tasks = reindexQuery.data?.items ?? [];
  const hasRunningTask = tasks.some((t) => t.status === 'pending' || t.status === 'running');

  useEffect(() => {
    if (prevRunningRef.current && !hasRunningTask) invalidateProjectKnowledge(queryClient, projectId);
    prevRunningRef.current = hasRunningTask;
  }, [hasRunningTask, queryClient, projectId]);

  const reindexAllMutation = useMutation({
    mutationFn: () => createKnowledgeReindex(projectId),
    onSuccess: (res) => { message.success(res.reused ? '已有进行中的全量向量重建任务，已复用该任务' : '已创建全量向量重建任务'); setReindexConfirm(false); void queryClient.invalidateQueries({ queryKey: ['knowledge-reindex', projectId] }); },
    onError: (err) => message.error(extractErrorMessage(err, '创建向量重建任务失败')),
  });
  const requeueMutation = useMutation({
    mutationFn: (id: string) => requeueKnowledgeOutbox(id),
    onSuccess: () => { message.success('已重新入队，等待后台投递'); setRequeueTarget(null); void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] }); },
    onError: (err) => message.error(extractErrorMessage(err, '重新投递失败')),
  });
  const cleanupMutation = useMutation({
    mutationFn: () => cleanupKnowledgeOutbox(),
    onSuccess: () => { message.success('已清理过期知识沉淀任务'); setCleanupConfirm(false); void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] }); },
    onError: (err) => message.error(extractErrorMessage(err, '清理失败')),
  });

  const openNode = (id: string) => { const next = new URLSearchParams(searchParams); next.set('node', id); setSearchParams(next, { replace: true }); };
  const closeNode = () => { const next = new URLSearchParams(searchParams); next.delete('node'); setSearchParams(next, { replace: true }); };

  if (!perm.canManage) {
    return (
      <div className="rr-page">
        <PageHeader level={2} title="质量维护" />
        <div className="rr-panel"><div className="rr-error" role="alert"><span className="rr-error-icon"><LockKeyhole size={20} /></span><div className="rr-error-title">无权限访问质量维护</div><div className="rr-error-desc">质量维护仅项目所有者、管理员与 PM（canManage）可用。</div></div></div>
      </div>
    );
  }
  if (overviewQuery.isLoading) {
    return <div className="rr-page"><Skeleton variant="cards" rows={4} /><Skeleton rows={6} /></div>;
  }
  if (overviewQuery.isError || !overviewQuery.data) {
    return <div className="rr-page"><PageHeader level={2} title="质量维护" /><div className="rr-panel"><ErrorState title="质量维护数据加载失败" description="暂时无法获取项目质量概览。" onRetry={() => void overviewQuery.refetch()} /></div></div>;
  }

  const overview = overviewQuery.data;
  const embedding = overview.health.embedding;
  const embeddingOk = embedding.ok === true;
  const readyPct = Math.round((overview.embeddings.ready_ratio ?? 0) * 100);
  const outboxStats = outboxStatsQuery.data?.stats;
  const outboxItems = outboxListQuery.data?.items ?? [];
  const orphans = overview.quality.orphan_node_ids.filter((id) => {
    if (!orphanKeyword.trim()) return true;
    const node = nodeMap.get(id);
    return `${node?.topic ?? ''} ${node?.knowledge_type ?? ''} ${id}`.toLowerCase().includes(orphanKeyword.trim().toLowerCase());
  });

  const taskColumns: ColumnsType<KnowledgeReindexTask> = [
    { title: '任务', dataIndex: 'task_id', key: 'task', width: 130, render: (v: string) => <span className="mono" title={v}>{shortId(v, 12)}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 94, render: (s: string) => <TaskStatusBadge family="reindex" status={s} /> },
    {
      title: '进度', key: 'progress', width: 150,
      render: (_: unknown, t) => {
        const pct = t.total > 0 ? Math.min(100, Math.round((t.processed / t.total) * 100)) : t.status === 'done' ? 100 : 0;
        return <div><div style={{ width: 100, height: 5, background: 'var(--color-bg-tertiary)', borderRadius: 3, overflow: 'hidden' }}><div style={{ width: `${pct}%`, height: '100%', background: t.status === 'failed' ? 'var(--state-error)' : t.status === 'done' ? 'var(--state-success)' : 'var(--rr-accent)' }} /></div><span className="rr-muted">{t.processed}/{t.total || '—'}</span></div>;
      },
    },
    { title: '范围', key: 'scope', width: 96, render: (_: unknown, t) => t.target_node_ids.length > 0 ? `${t.target_node_ids.length} 个节点` : '全项目' },
    { title: '创建', dataIndex: 'created_at', key: 'created', width: 150, render: (v: string, t) => <div><div className="rr-muted">{formatDateTime(v)}</div><div className="rr-muted">{t.created_by || '系统'}</div></div> },
    { title: '说明', key: 'note', width: 170, render: (_: unknown, t) => <span style={{ color: t.error ? 'var(--state-error)' : 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)' }}>{t.error || (t.status === 'done' ? '重建完成' : t.status === 'running' ? '执行中' : '—')}</span> },
  ];

  const outboxColumns: ColumnsType<KnowledgeOutboxItem> = [
    { title: '操作标识', dataIndex: 'operation_id', key: 'op', width: 170, render: (v: string) => <span className="mono" title={v}>{shortId(v, 18)}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 96, render: (s: string) => { const cfg = OUTBOX_STATUS[s] ?? { label: s, tone: 'neutral' }; return <StatusBadge label={cfg.label} tone={cfg.tone as never} size="small" />; } },
    { title: '重试', key: 'retry', width: 76, render: (_: unknown, r) => <span className="mono">{r.retry_count}/{r.max_retries}</span> },
    { title: '最近错误', dataIndex: 'last_error', key: 'error', width: 220, render: (v: string | null) => v ? <span style={{ color: 'var(--state-error)', fontSize: 'var(--text-xs)' }} title={v}>{v.length > 50 ? `${v.slice(0, 50)}…` : v}</span> : <span className="rr-muted">—</span> },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated', width: 130, render: (v: string) => <span className="rr-muted" title={formatDateTime(v)}>{formatTimeAgo(v)}</span> },
    { title: '操作', key: 'action', width: 100, render: (_: unknown, r) => r.status === 'dead_letter' ? <Button variant="secondary" size="sm" icon={<Clock3 size={12} />} onClick={() => setRequeueTarget(r)}>重新投递</Button> : <span className="rr-muted">—</span> },
  ];

  return (
    <div className="rr-page">
      <PageHeader
        level={2}
        title="质量维护"
        subtitle="查看向量检索服务、孤儿节点、重复分组与后台任务状态。"
        actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { invalidateProjectKnowledge(queryClient, projectId); void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] }); }}>刷新</Button>}
      />

      <div className="rr-metric-grid">
        <div className="rr-panel"><div className="rr-metric-label">向量检索服务（Embedding）</div><div style={{ marginTop: 6 }}><StatusBadge label={embeddingOk ? '正常' : embedding.ok === false ? '不可达' : '未知'} tone={embeddingOk ? 'success' : embedding.ok === false ? 'error' : 'neutral'} dot /></div><div className="rr-metric-hint" style={{ marginTop: 6 }}>{embedding.model ? `${embedding.model} · ${embedding.dimension ?? '—'} 维` : '未返回模型信息'}</div></div>
        <div className="rr-panel"><div className="rr-metric-label">重排序（Rerank）</div><div style={{ marginTop: 6 }}><StatusBadge label={embedding.has_rerank ? '已加载' : '未加载'} tone={embedding.has_rerank ? 'success' : 'neutral'} /></div><div className="rr-metric-hint" style={{ marginTop: 6 }}>用于知识检索结果精排</div></div>
        <div className="rr-panel"><div className="rr-metric-label">向量就绪</div><div className="rr-metric-value">{overview.embeddings.ready}/{overview.embeddings.total}</div><div className="rr-metric-hint">{readyPct}% 知识节点已有向量</div></div>
        <div className="rr-panel"><div className="rr-metric-label">孤儿节点 / 重复分组</div><div className="rr-metric-value" style={{ color: overview.quality.orphan_nodes > 0 ? 'var(--state-warning)' : undefined }}>{overview.quality.orphan_nodes} / {overview.quality.duplicate_groups_count}</div><div className="rr-metric-hint">无真实关系的节点 / 同名重复组</div></div>
      </div>

      <div className="rr-panel" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <h2 className="rr-card-title">维护操作</h2>
          <p className="rr-muted" style={{ marginTop: 2 }}>重建全部向量会在后台为项目所有已生效知识节点重新生成向量，期间检索可继续使用已有向量。</p>
        </div>
        <Button variant="primary" icon={<Wrench size={14} />} loading={reindexAllMutation.isPending} disabled={hasRunningTask} onClick={() => setReindexConfirm(true)}>
          {hasRunningTask ? '重建任务运行中…' : '重建全部向量'}
        </Button>
      </div>

      <div className="rr-two-col">
        <div className="rr-panel">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 10 }}>
            <h2 className="rr-card-title">孤儿节点（{overview.quality.orphan_nodes}）</h2>
            <div style={{ position: 'relative' }}>
              <Search size={13} style={{ position: 'absolute', left: 8, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
              <input className="knowledge-input" style={{ height: 30, width: 180, paddingLeft: 26 }} placeholder="搜索孤儿节点…" value={orphanKeyword} onChange={(e) => { setOrphanKeyword(e.target.value); setOrphanLimit(20); }} aria-label="搜索孤儿节点" />
            </div>
          </div>
          {overview.quality.orphan_node_ids.length === 0 ? <div className="rr-muted">无孤儿节点，图谱连通性良好。</div> : orphans.length === 0 ? <div className="rr-muted">没有匹配的孤儿节点。</div> : (
            <>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 260, overflowY: 'auto' }}>
                {orphans.slice(0, orphanLimit).map((id) => {
                  const node = nodeMap.get(id);
                  return (
                    <button key={id} type="button" className="knowledge-node-row" onClick={() => openNode(id)}>
                      <StatusBadge label={getKnowledgeTypeLabel(node?.knowledge_type)} tone="neutral" size="small" />
                      <span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-sm)' }}>{node?.topic ?? shortId(id, 14)}</span>
                    </button>
                  );
                })}
              </div>
              {orphans.length > orphanLimit && <button type="button" className="knowledge-link-btn" style={{ marginTop: 8 }} onClick={() => setOrphanLimit((v) => v + 20)}>显示更多（剩余 {orphans.length - orphanLimit}）</button>}
            </>
          )}
        </div>

        <div className="rr-panel">
          <h2 className="rr-card-title" style={{ marginBottom: 10 }}>重复分组（{overview.quality.duplicate_groups_count} 组 / {overview.quality.duplicate_node_count} 节点）</h2>
          {overview.quality.duplicate_groups.length === 0 ? <div className="rr-muted">无重复标题节点，数据质量良好。</div> : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflowY: 'auto' }}>
              {overview.quality.duplicate_groups.map((group) => (
                <div key={`${group.type}-${group.title}`} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px', background: 'var(--color-bg)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>
                    <StatusBadge label={getKnowledgeTypeLabel(group.type)} tone="neutral" size="small" />
                    <span className="rr-truncate" style={{ flex: 1 }}>{group.title}</span>
                    <span className="rr-muted">×{group.count}</span>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                    {group.node_ids.map((id) => <button key={id} type="button" className="knowledge-link-btn mono" onClick={() => openNode(id)}>{shortId(id, 8)}</button>)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="rr-panel rr-panel--flush">
        <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 className="rr-card-title">向量重建任务</h2>
          <span className="rr-muted">{hasRunningTask ? '任务运行中，每 3 秒自动刷新' : `共 ${tasks.length} 条`}</span>
        </div>
        {reindexQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={3} /></div> : reindexQuery.isError ? (
          <ErrorState compact title="向量重建任务加载失败" onRetry={() => void reindexQuery.refetch()} />
        ) : tasks.length === 0 ? (
          <EmptyState compact title="暂无向量重建任务" description="点击上方“重建全部向量”或在节点详情中重新嵌入后会出现在这里。" />
        ) : (
          <Table<KnowledgeReindexTask> dataSource={tasks} columns={taskColumns} rowKey="task_id" size="small" scroll={{ x: 800 }} pagination={{ pageSize: 10, showSizeChanger: false }} />
        )}
      </div>

      <details className="rr-panel">
        <summary style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <GitBranch size={14} /><strong style={{ fontSize: 'var(--text-base)' }}>知识沉淀队列（Outbox）</strong>
          <span className="rr-muted">仅全局管理员可查看与重投；用于知识变更的事件投递与补偿</span>
        </summary>
        <div style={{ marginTop: 12 }}>
          {!isAdmin ? <div className="rr-muted">仅全局管理员可查看、重投与清理知识沉淀队列任务。</div> : (
            <>
              <div className="rr-toolbar" style={{ marginBottom: 10 }}>
                {(['delivered', 'pending', 'processing', 'dead_letter'] as const).map((key) => (
                  <StatusBadge key={key} label={`${OUTBOX_STATUS[key].label} ${outboxStats ? formatNumber(outboxStats[key]) : '—'}`} tone={OUTBOX_STATUS[key].tone} size="small" />
                ))}
                <select className="knowledge-select" style={{ height: 28, marginLeft: 'auto' }} value={outboxStatus} onChange={(e) => setOutboxStatus(e.target.value)} aria-label="队列状态筛选">
                  <option value="">全部状态</option><option value="dead_letter">死信</option><option value="pending">待投递</option><option value="processing">投递中</option><option value="delivered">已送达</option>
                </select>
                <Button variant="danger" size="sm" icon={<Trash2 size={12} />} disabled={cleanupMutation.isPending} onClick={() => setCleanupConfirm(true)}>清理过期</Button>
              </div>
              {outboxListQuery.isLoading ? <Skeleton variant="table" rows={3} /> : outboxListQuery.isError ? <ErrorState compact title="知识沉淀队列加载失败" onRetry={() => void outboxListQuery.refetch()} /> : outboxItems.length === 0 ? <div className="rr-muted">当前筛选条件下没有队列记录。</div> : (
                <Table<KnowledgeOutboxItem> dataSource={outboxItems} columns={outboxColumns} rowKey="id" size="small" scroll={{ x: 860 }} pagination={{ pageSize: 10, showSizeChanger: false }} />
              )}
            </>
          )}
        </div>
      </details>

      <details className="rr-panel">
        <summary style={{ cursor: 'pointer', fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>技术说明与原始指标</summary>
        <div style={{ marginTop: 10 }}>
          <JsonViewer value={{ embeddings: overview.embeddings, quality: { ...overview.quality, orphan_node_ids: overview.quality.orphan_node_ids.slice(0, 5) }, health: overview.health }} summary="展开原始指标" maxLines={10} />
        </div>
      </details>

      <ConfirmDialog open={reindexConfirm} title="重建项目全部知识向量？" description="将为项目内所有已生效知识节点重新生成向量（后台任务执行），期间检索可继续使用已有向量。" impact="全量重建可能占用较多计算资源，请确认当前无高负载任务。" confirmText="开始重建" loading={reindexAllMutation.isPending} onCancel={() => setReindexConfirm(false)} onConfirm={() => reindexAllMutation.mutate()} />
      <ConfirmDialog open={cleanupConfirm} title="清理过期知识沉淀任务？" description="过期未完成的任务会转为死信，已完成的过期记录会被删除。" impact="该操作不可撤销。" confirmText="确认清理" danger loading={cleanupMutation.isPending} onCancel={() => setCleanupConfirm(false)} onConfirm={() => cleanupMutation.mutate()} />
      <ConfirmDialog open={!!requeueTarget} title="重新投递该队列任务？" description="任务将重新进入待投递队列，由后台 worker 再次尝试。" confirmText="确认重新投递" loading={requeueMutation.isPending} onCancel={() => setRequeueTarget(null)} onConfirm={() => { if (requeueTarget) requeueMutation.mutate(requeueTarget.id); }} />

      <NodeDetailDrawer projectId={projectId} nodeId={selectedNodeId} open={!!selectedNodeId} onClose={closeNode} onSelectNode={openNode} />
    </div>
  );
}
