import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Clock3, LockKeyhole, RefreshCw, Trash2, Wrench } from 'lucide-react';
import {
  cleanupKnowledgeOutbox,
  createKnowledgeReindex,
  getKnowledgeOutboxStats,
  getKnowledgeReindexTasks,
  listKnowledgeOutbox,
  requeueKnowledgeOutbox,
} from '@/api/knowledge';
import { listProjects } from '@/api/projects';
import type { KnowledgeOutboxItem, KnowledgeReindexTask } from '@/types/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import TaskStatusBadge from '@/components/ui/TaskStatusBadge';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatNumber, formatTimeAgo, shortId } from '@/utils/format';

const OUTBOX_STATUS: Record<string, { label: string; tone: 'success' | 'warning' | 'error' | 'info' | 'neutral' }> = {
  pending: { label: '待投递', tone: 'warning' },
  processing: { label: '投递中', tone: 'accent' as never },
  delivered: { label: '已送达', tone: 'success' },
  dead_letter: { label: '死信', tone: 'error' },
};

/** 系统设置 / 系统运维：仅全局管理员可用，承载向量重建与 Outbox 运维。 */
export default function SystemOpsPage() {
  const perm = usePermission();
  const isAdmin = perm.isGlobalAdmin;
  const queryClient = useQueryClient();
  const [reindexProjectId, setReindexProjectId] = useState('');
  const [outboxStatus, setOutboxStatus] = useState('');
  const [reindexConfirm, setReindexConfirm] = useState(false);
  const [cleanupConfirm, setCleanupConfirm] = useState(false);
  const [requeueTarget, setRequeueTarget] = useState<KnowledgeOutboxItem | null>(null);

  const projectsQuery = useQuery({ queryKey: ['projects', 'ops'], queryFn: () => listProjects({ limit: 100 }), enabled: isAdmin, staleTime: 60_000 });
  const projects = projectsQuery.data?.items ?? [];
  const effectiveProjectId = reindexProjectId || projects[0]?.id || '';

  const reindexQuery = useQuery({
    queryKey: ['knowledge-reindex', effectiveProjectId],
    queryFn: () => getKnowledgeReindexTasks(effectiveProjectId, { limit: 20 }),
    enabled: isAdmin && !!effectiveProjectId,
    retry: false,
    refetchInterval: (q) => {
      const items = q.state.data?.items ?? [];
      return items.some((t) => t.status === 'pending' || t.status === 'running') ? 3000 : false;
    },
  });
  const outboxStatsQuery = useQuery({
    queryKey: ['knowledge-outbox', 'stats', 'global'],
    queryFn: () => getKnowledgeOutboxStats(),
    enabled: isAdmin,
    refetchInterval: 15_000,
  });
  const outboxListQuery = useQuery({
    queryKey: ['knowledge-outbox', 'list', 'global', outboxStatus],
    queryFn: () => listKnowledgeOutbox({ status: outboxStatus || undefined, limit: 20 }),
    enabled: isAdmin,
    refetchInterval: 15_000,
  });

  const tasks = reindexQuery.data?.items ?? [];
  const hasRunningTask = tasks.some((t) => t.status === 'pending' || t.status === 'running');

  const reindexAllMutation = useMutation({
    mutationFn: () => createKnowledgeReindex(effectiveProjectId),
    onSuccess: (res) => {
      message.success(res.reused ? '已有进行中的全量向量重建任务，已复用该任务' : '已创建全量向量重建任务');
      setReindexConfirm(false);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-reindex', effectiveProjectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '创建向量重建任务失败')),
  });
  const requeueMutation = useMutation({
    mutationFn: (id: string) => requeueKnowledgeOutbox(id),
    onSuccess: () => {
      message.success('已重新入队，等待后台投递');
      setRequeueTarget(null);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '重新投递失败')),
  });
  const cleanupMutation = useMutation({
    mutationFn: () => cleanupKnowledgeOutbox(),
    onSuccess: () => {
      message.success('已清理过期知识沉淀任务');
      setCleanupConfirm(false);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '清理失败')),
  });

  if (!isAdmin) {
    return (
      <div className="rr-page">
        <div className="rr-panel">
          <div className="rr-error" role="alert">
            <span className="rr-error-icon"><LockKeyhole size={20} /></span>
            <div className="rr-error-title">无权限访问系统运维</div>
            <div className="rr-error-desc">系统运维包含向量重建任务与 Outbox 队列，仅全局管理员可用。</div>
          </div>
        </div>
      </div>
    );
  }

  const outboxStats = outboxStatsQuery.data?.stats;
  const outboxItems = outboxListQuery.data?.items ?? [];

  const taskColumns: ColumnsType<KnowledgeReindexTask> = [
    { title: '任务', dataIndex: 'task_id', key: 'task', width: 130, render: (v: string) => <span className="mono" title={v}>{shortId(v, 12)}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 94, render: (s: string) => <TaskStatusBadge family="reindex" status={s} /> },
    {
      title: '进度', key: 'progress', width: 150,
      render: (_: unknown, t) => {
        const pct = t.total > 0 ? Math.min(100, Math.round((t.processed / t.total) * 100)) : t.status === 'done' ? 100 : 0;
        return (
          <div>
            <div style={{ width: 100, height: 5, background: 'var(--color-bg-tertiary)', borderRadius: 3, overflow: 'hidden' }}>
              <div style={{ width: `${pct}%`, height: '100%', background: t.status === 'failed' ? 'var(--state-error)' : t.status === 'done' ? 'var(--state-success)' : 'var(--rr-accent)' }} />
            </div>
            <span className="rr-muted">{t.processed}/{t.total || '—'}</span>
          </div>
        );
      },
    },
    { title: '范围', key: 'scope', width: 96, render: (_: unknown, t) => (t.target_node_ids.length > 0 ? `${t.target_node_ids.length} 个节点` : '全项目') },
    { title: '创建', dataIndex: 'created_at', key: 'created', width: 150, render: (v: string, t) => <div><div className="rr-muted">{formatDateTime(v)}</div><div className="rr-muted">{t.created_by || '系统'}</div></div> },
    { title: '说明', key: 'note', width: 170, render: (_: unknown, t) => <span style={{ color: t.error ? 'var(--state-error)' : 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)' }}>{t.error || (t.status === 'done' ? '重建完成' : t.status === 'running' ? '执行中' : '—')}</span> },
  ];

  const outboxColumns: ColumnsType<KnowledgeOutboxItem> = [
    { title: '操作标识', dataIndex: 'operation_id', key: 'op', width: 170, render: (v: string) => <span className="mono" title={v}>{shortId(v, 18)}</span> },
    { title: '项目', dataIndex: 'project_id', key: 'project', width: 130, render: (v: string) => <span className="mono" title={v}>{shortId(v, 10)}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 96, render: (s: string) => { const cfg = OUTBOX_STATUS[s] ?? { label: s, tone: 'neutral' }; return <StatusBadge label={cfg.label} tone={cfg.tone as never} size="small" />; } },
    { title: '重试', key: 'retry', width: 76, render: (_: unknown, r) => <span className="mono">{r.retry_count}/{r.max_retries}</span> },
    { title: '最近错误', dataIndex: 'last_error', key: 'error', width: 220, render: (v: string | null) => (v ? <span style={{ color: 'var(--state-error)', fontSize: 'var(--text-xs)' }} title={v}>{v.length > 50 ? `${v.slice(0, 50)}…` : v}</span> : <span className="rr-muted">—</span>) },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated', width: 130, render: (v: string) => <span className="rr-muted" title={formatDateTime(v)}>{formatTimeAgo(v)}</span> },
    { title: '操作', key: 'action', width: 100, render: (_: unknown, r) => (r.status === 'dead_letter' ? <Button variant="secondary" size="sm" icon={<Clock3 size={12} />} onClick={() => setRequeueTarget(r)}>重新投递</Button> : <span className="rr-muted">—</span>) },
  ];

  return (
    <div className="ops-page">
      <PageHeader
        level={2}
        title="系统运维"
        subtitle="系统级维护：项目向量重建任务、知识沉淀 Outbox 队列与状态统计。"
        actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void reindexQuery.refetch(); void outboxStatsQuery.refetch(); void outboxListQuery.refetch(); }}>刷新</Button>}
      />

      <section className="rr-panel" aria-label="向量重建任务">
        <div className="rr-toolbar" style={{ justifyContent: 'space-between', flexWrap: 'wrap' }}>
          <div>
            <h2 className="rr-card-title">向量重建任务</h2>
            <p className="rr-muted" style={{ marginTop: 2 }}>按项目查看与发起知识向量全量重建；任务由后台执行，期间检索可继续使用已有向量。</p>
          </div>
          <div className="rr-toolbar">
            <label className="rr-field-label" htmlFor="ops-reindex-project">项目</label>
            <select
              id="ops-reindex-project"
              className="knowledge-select"
              value={effectiveProjectId}
              onChange={(e) => setReindexProjectId(e.target.value)}
              disabled={projectsQuery.isLoading || projects.length === 0}
              aria-label="选择向量重建项目"
            >
              {projects.length === 0 && <option value="">暂无可选项目</option>}
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <Button
              variant="primary"
              icon={<Wrench size={14} />}
              loading={reindexAllMutation.isPending}
              disabled={!effectiveProjectId || hasRunningTask}
              onClick={() => setReindexConfirm(true)}
            >
              {hasRunningTask ? '重建任务运行中…' : '重建全部向量'}
            </Button>
          </div>
        </div>
        <div style={{ marginTop: 12 }}>
          {!effectiveProjectId ? (
            <EmptyState compact title="请选择项目" description="选择项目后可查看其向量重建任务。" />
          ) : reindexQuery.isLoading ? (
            <Skeleton variant="table" rows={3} />
          ) : reindexQuery.isError ? (
            <ErrorState compact title="向量重建任务加载失败" onRetry={() => void reindexQuery.refetch()} />
          ) : tasks.length === 0 ? (
            <EmptyState compact title="暂无向量重建任务" description="点击“重建全部向量”后任务会出现在这里。" />
          ) : (
            <Table<KnowledgeReindexTask> dataSource={tasks} columns={taskColumns} rowKey="task_id" size="small" scroll={{ x: 800 }} pagination={{ pageSize: 10, showSizeChanger: false }} />
          )}
        </div>
      </section>

      <section className="rr-panel" aria-label="知识沉淀队列">
        <div className="rr-toolbar" style={{ justifyContent: 'space-between', flexWrap: 'wrap', marginBottom: 10 }}>
          <div>
            <h2 className="rr-card-title">知识沉淀队列（Outbox）</h2>
            <p className="rr-muted" style={{ marginTop: 2 }}>仅全局管理员可查看、重投与清理；用于知识变更的事件投递与补偿。</p>
          </div>
          <div className="rr-toolbar">
            {(['delivered', 'pending', 'processing', 'dead_letter'] as const).map((key) => (
              <StatusBadge key={key} label={`${OUTBOX_STATUS[key].label} ${outboxStats ? formatNumber(outboxStats[key]) : '—'}`} tone={OUTBOX_STATUS[key].tone} size="small" />
            ))}
            <select className="knowledge-select" style={{ height: 28 }} value={outboxStatus} onChange={(e) => setOutboxStatus(e.target.value)} aria-label="队列状态筛选">
              <option value="">全部状态</option>
              <option value="dead_letter">死信</option>
              <option value="pending">待投递</option>
              <option value="processing">投递中</option>
              <option value="delivered">已送达</option>
            </select>
            <Button variant="danger" size="sm" icon={<Trash2 size={12} />} disabled={cleanupMutation.isPending} onClick={() => setCleanupConfirm(true)}>清理过期</Button>
          </div>
        </div>
        {outboxListQuery.isLoading ? (
          <Skeleton variant="table" rows={4} />
        ) : outboxListQuery.isError ? (
          <ErrorState compact title="知识沉淀队列加载失败" onRetry={() => void outboxListQuery.refetch()} />
        ) : outboxItems.length === 0 ? (
          <EmptyState compact title="暂无队列记录" description="当前筛选条件下没有 Outbox 队列记录。" />
        ) : (
          <Table<KnowledgeOutboxItem> dataSource={outboxItems} columns={outboxColumns} rowKey="id" size="small" scroll={{ x: 900 }} pagination={{ pageSize: 10, showSizeChanger: false }} />
        )}
      </section>

      <ConfirmDialog open={reindexConfirm} title="重建项目全部知识向量？" description="将为所选项目内所有已生效知识节点重新生成向量（后台任务执行），期间检索可继续使用已有向量。" impact="全量重建可能占用较多计算资源，请确认当前无高负载任务。" confirmText="开始重建" loading={reindexAllMutation.isPending} onCancel={() => setReindexConfirm(false)} onConfirm={() => reindexAllMutation.mutate()} />
      <ConfirmDialog open={cleanupConfirm} title="清理过期知识沉淀任务？" description="过期未完成的任务会转为死信，已完成的过期记录会被删除。" impact="该操作不可撤销。" confirmText="确认清理" danger loading={cleanupMutation.isPending} onCancel={() => setCleanupConfirm(false)} onConfirm={() => cleanupMutation.mutate()} />
      <ConfirmDialog open={!!requeueTarget} title="重新投递该队列任务？" description="任务将重新进入待投递队列，由后台 worker 再次尝试。" confirmText="确认重新投递" loading={requeueMutation.isPending} onCancel={() => setRequeueTarget(null)} onConfirm={() => { if (requeueTarget) requeueMutation.mutate(requeueTarget.id); }} />
    </div>
  );
}
