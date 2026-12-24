import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Modal, Spin, message } from 'antd';
import { useParams } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock3,
  Database,
  GitBranch,
  Layers,
  RefreshCw,
  RotateCcw,
  Send,
  Trash2,
  Wrench,
} from 'lucide-react';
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
import type { KnowledgeEntry, KnowledgeReindexTask } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { useAuth } from '@/context/AuthContext';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { formatDateTime, formatNumber, formatTimeAgo, truncateId } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

const TASK_STATUS: Record<string, { color: string; label: string }> = {
  pending: { color: '#CA8A04', label: '等待中' },
  running: { color: '#2563EB', label: '运行中' },
  done: { color: '#16A34A', label: '已完成' },
  failed: { color: '#DC2626', label: '失败' },
};

const OUTBOX_STATUS: Record<string, { color: string; label: string }> = {
  pending: { color: '#CA8A04', label: '待投递' },
  processing: { color: '#2563EB', label: '投递中' },
  delivered: { color: '#16A34A', label: '已送达' },
  dead_letter: { color: '#DC2626', label: '死信' },
};

function Panel({
  title,
  icon,
  extra,
  children,
  style,
}: {
  title: string;
  icon?: React.ReactNode;
  extra?: React.ReactNode;
  children: React.ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <div className="knowledge-panel" style={style}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 12 }}>
        <h3 style={{ margin: 0, display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
          {icon}
          {title}
        </h3>
        {extra}
      </div>
      {children}
    </div>
  );
}

function TaskProgress({ task }: { task: KnowledgeReindexTask }) {
  const total = Math.max(task.total, 0);
  const processed = Math.min(task.processed, total || task.processed);
  const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : task.status === 'done' ? 100 : 0;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div style={{ width: 90, height: 5, background: 'var(--color-bg-tertiary)', borderRadius: 3, overflow: 'hidden', flexShrink: 0 }}>
        <div
          style={{
            height: '100%',
            width: `${pct}%`,
            background: task.status === 'failed' ? 'var(--state-error)' : task.status === 'done' ? 'var(--state-success)' : 'var(--rr-accent)',
            transition: 'width 200ms ease',
          }}
        />
      </div>
      <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)', whiteSpace: 'nowrap' }}>
        {processed}/{total || '—'}
      </span>
    </div>
  );
}

export default function KnowledgeOpsPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_superuser || user?.role?.toLowerCase() === 'admin');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [outboxStatus, setOutboxStatus] = useState('');
  const prevRunningRef = useRef(false);

  const overviewQuery = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
  });

  const knowledgeQuery = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
    enabled: !!projectId,
  });

  const reindexQuery = useQuery({
    queryKey: ['knowledge-reindex', projectId],
    queryFn: () => getKnowledgeReindexTasks(projectId, { limit: 20 }),
    enabled: !!projectId,
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((t) => t.status === 'pending' || t.status === 'running') ? 3000 : false;
    },
  });

  const outboxStatsQuery = useQuery({
    queryKey: ['knowledge-outbox', 'stats', projectId],
    queryFn: () => getKnowledgeOutboxStats(projectId),
    enabled: isAdmin && !!projectId,
    refetchInterval: 15_000,
  });

  const outboxListQuery = useQuery({
    queryKey: ['knowledge-outbox', 'list', projectId, outboxStatus],
    queryFn: () =>
      listKnowledgeOutbox({
        project_id: projectId,
        status: outboxStatus || undefined,
        limit: 20,
      }),
    enabled: isAdmin && !!projectId,
    refetchInterval: 15_000,
  });

  const nodeMap = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const item of knowledgeQuery.data?.items ?? []) {
      map.set(item.knowledge_id, item);
    }
    return map;
  }, [knowledgeQuery.data]);

  const reindexAllMutation = useMutation({
    mutationFn: () => createKnowledgeReindex(projectId),
    onSuccess: (res) => {
      message.success(res.reused ? '已有进行中的全量向量重建任务，已复用该任务' : '已创建全量向量重建任务');
      void queryClient.invalidateQueries({ queryKey: ['knowledge-reindex', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '创建向量重建任务失败')),
  });

  const requeueMutation = useMutation({
    mutationFn: (id: string) => requeueKnowledgeOutbox(id),
    onSuccess: () => {
      message.success('已重新入队，等待 worker 投递');
      void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '重新投递失败')),
  });

  const cleanupMutation = useMutation({
    mutationFn: () => cleanupKnowledgeOutbox(),
    onSuccess: () => {
      message.success('已清理过期 outbox 任务');
      void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '清理 outbox 失败')),
  });

  const tasks = reindexQuery.data?.items ?? [];
  const hasRunningTask = tasks.some((t) => t.status === 'pending' || t.status === 'running');

  useEffect(() => {
    if (prevRunningRef.current && !hasRunningTask) {
      // 重建任务刚结束：刷新总览与知识列表中的向量就绪状态
      invalidateProjectKnowledge(queryClient, projectId);
    }
    prevRunningRef.current = hasRunningTask;
  }, [hasRunningTask, queryClient, projectId]);

  const handleReindexAll = () => {
    Modal.confirm({
      title: '重建项目全部知识向量？',
      content: '将为项目内所有已生效知识节点重新生成向量（后台任务执行），期间检索可继续使用已有向量。',
      okText: '开始重建',
      cancelText: '取消',
      onOk: async () => {
        try {
          await reindexAllMutation.mutateAsync();
        } catch {
          // 错误提示已由 mutation onError 统一展示
        }
      },
    });
  };

  const handleCleanup = () => {
    Modal.confirm({
      title: '清理过期 outbox 任务？',
      content: '过期未完成的任务会转为 dead_letter，已完成的过期记录会被删除；该操作不可撤销。',
      okText: '确认清理',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await cleanupMutation.mutateAsync();
        } catch {
          // 错误提示已由 mutation onError 统一展示
        }
      },
    });
  };

  if (overviewQuery.isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  if (overviewQuery.isError || !overviewQuery.data) {
    return (
      <div className="knowledge-panel" style={{ padding: '48px 0' }}>
        <Empty description="加载运维数据失败">
          <Button variant="primary" onClick={() => void overviewQuery.refetch()}>
            重试
          </Button>
        </Empty>
      </div>
    );
  }

  const overview = overviewQuery.data;
  const embedding = overview.health.embedding;
  const embeddingOk = embedding.ok === true;
  const readyPct = Math.round((overview.embeddings.ready_ratio ?? 0) * 100);
  const outboxStats = outboxStatsQuery.data?.stats;
  const outboxItems = outboxListQuery.data?.items ?? [];

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span className={`knowledge-badge ${embeddingOk ? 'success' : embedding.ok === false ? 'error' : 'default'}`}>
            {embeddingOk ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />}
            Embedding {embeddingOk ? '正常' : embedding.ok === false ? '不可达' : '未知'}
            {embedding.model ? ` · ${embedding.model}` : ''}
            {embedding.dimension ? ` · ${embedding.dimension} 维` : ''}
          </span>
          {embedding.has_rerank && <span className="knowledge-badge info">Rerank 已加载</span>}
          <span className="knowledge-stat-pill">
            <Database size={12} /> 向量就绪 {overview.embeddings.ready}/{overview.embeddings.total}（{readyPct}%）
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Button
            variant="ghost"
            size="small"
            icon={<RefreshCw size={13} />}
            onClick={() => {
              invalidateProjectKnowledge(queryClient, projectId);
              void queryClient.invalidateQueries({ queryKey: ['knowledge-outbox'] });
            }}
          >
            刷新
          </Button>
          <Button
            variant="accent"
            size="small"
            icon={<Wrench size={13} />}
            disabled={reindexAllMutation.isPending || hasRunningTask}
            onClick={handleReindexAll}
          >
            {hasRunningTask ? '重建任务运行中...' : reindexAllMutation.isPending ? '提交中...' : '重建全部向量'}
          </Button>
        </div>
      </div>

      <div className="knowledge-grid-2" style={{ marginBottom: 16 }}>
        <Panel
          title="孤儿节点"
          icon={<AlertTriangle size={14} color={overview.quality.orphan_nodes > 0 ? 'var(--state-error)' : 'var(--state-success)'} />}
          extra={<span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>共 {overview.quality.orphan_nodes} 个</span>}
        >
          {overview.quality.orphan_node_ids.length === 0 ? (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', padding: '12px 0' }}>
              无孤儿节点，图谱连通性良好
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 220, overflowY: 'auto' }}>
              {overview.quality.orphan_node_ids.slice(0, 12).map((id) => {
                const node = nodeMap.get(id);
                return (
                  <button
                    key={id}
                    type="button"
                    className="knowledge-node-row"
                    onClick={() => setSelectedNodeId(id)}
                    title="查看节点详情"
                  >
                    <span style={{ fontSize: 10, color: 'var(--color-text-tertiary)', flexShrink: 0, minWidth: 56 }}>
                      {getKnowledgeTypeLabel(node?.knowledge_type)}
                    </span>
                    <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-primary)' }}>
                      {node?.topic ?? truncateId(id, 14)}
                    </span>
                    {node && (
                      <span style={{ fontSize: 10, color: 'var(--color-text-quaternary)', flexShrink: 0 }}>
                        {node.freshness === 'active' ? '活跃' : node.freshness}
                      </span>
                    )}
                  </button>
                );
              })}
              {overview.quality.orphan_nodes > 12 && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', paddingTop: 4 }}>
                  还有 {overview.quality.orphan_nodes - 12} 个孤儿节点未展示
                </div>
              )}
            </div>
          )}
        </Panel>

        <Panel
          title="重复分组"
          icon={<Layers size={14} color={overview.quality.duplicate_groups_count > 0 ? 'var(--state-warning)' : 'var(--state-success)'} />}
          extra={<span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>共 {overview.quality.duplicate_groups_count} 组 / {overview.quality.duplicate_node_count} 节点</span>}
        >
          {overview.quality.duplicate_groups.length === 0 ? (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', padding: '12px 0' }}>
              无重复标题节点，数据质量良好
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 220, overflowY: 'auto' }}>
              {overview.quality.duplicate_groups.map((group) => (
                <div
                  key={`${group.type}-${group.title}`}
                  style={{
                    border: '1px solid var(--color-border-light)',
                    borderRadius: 6,
                    padding: '7px 9px',
                    background: 'var(--color-bg)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>
                    <span style={{ color: 'var(--color-text-tertiary)', flexShrink: 0 }}>
                      {getKnowledgeTypeLabel(group.type)}
                    </span>
                    <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--color-text-primary)' }}>
                      {group.title}
                    </span>
                    <span style={{ color: 'var(--state-warning)', flexShrink: 0 }}>×{group.count}</span>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 5 }}>
                    {group.node_ids.map((id) => (
                      <button
                        key={id}
                        type="button"
                        className="knowledge-link-btn mono"
                        style={{ fontSize: 10 }}
                        onClick={() => setSelectedNodeId(id)}
                      >
                        {truncateId(id, 10)}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>

      <Panel
        title="向量重建任务"
        icon={<GitBranch size={14} />}
        extra={
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            {hasRunningTask && (
              <>
                <Activity size={12} color="var(--state-info)" /> 每 3 秒自动刷新
              </>
            )}
            <button type="button" className="knowledge-link-btn" onClick={() => void reindexQuery.refetch()}>
              <RotateCcw size={11} /> 刷新
            </button>
          </span>
        }
        style={{ marginBottom: 16 }}
      >
        {reindexQuery.isLoading ? (
          <div style={{ padding: '20px 0', display: 'flex', justifyContent: 'center' }}>
            <Spin size="small" />
          </div>
        ) : tasks.length === 0 ? (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', padding: '12px 0' }}>
            暂无向量重建任务；可点击右上角“重建全部向量”或节点详情中的“重新嵌入”。
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-xs)' }}>
              <thead>
                <tr style={{ color: 'var(--color-text-tertiary)', textAlign: 'left' }}>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>任务</th>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>状态</th>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>进度</th>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>范围</th>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>创建</th>
                  <th style={{ padding: '6px 8px', fontWeight: 500 }}>说明</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((task) => {
                  const statusCfg = TASK_STATUS[task.status] ?? { color: '#6B7280', label: task.status };
                  return (
                    <tr key={task.task_id} style={{ borderTop: '1px solid var(--color-divider)' }}>
                      <td style={{ padding: '8px' }}>
                        <code className="mono" title={task.task_id}>{truncateId(task.task_id, 12)}</code>
                      </td>
                      <td style={{ padding: '8px' }}>
                        <StatusTag color={statusCfg.color} bg={`${statusCfg.color}1A`} label={statusCfg.label} size="small" />
                      </td>
                      <td style={{ padding: '8px' }}>
                        <TaskProgress task={task} />
                        {task.reindexed > 0 && (
                          <div style={{ fontSize: 10, color: 'var(--color-text-quaternary)', marginTop: 2 }}>
                            已重嵌 {task.reindexed}
                          </div>
                        )}
                      </td>
                      <td style={{ padding: '8px', color: 'var(--color-text-secondary)' }}>
                        {task.target_node_ids.length > 0 ? `${task.target_node_ids.length} 个节点` : '全项目'}
                      </td>
                      <td style={{ padding: '8px', color: 'var(--color-text-tertiary)' }}>
                        <div>{formatDateTime(task.created_at)}</div>
                        <div style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }}>{task.created_by || '系统'}</div>
                      </td>
                      <td style={{ padding: '8px', color: task.error ? 'var(--state-error)' : 'var(--color-text-tertiary)', maxWidth: 240, wordBreak: 'break-word' }}>
                        {task.error || (task.status === 'done' ? '重建完成' : task.status === 'running' ? '执行中' : '—')}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel
        title="知识沉淀 Outbox"
        icon={<Send size={14} />}
        extra={
          isAdmin ? (
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <select
                value={outboxStatus}
                onChange={(e) => setOutboxStatus(e.target.value)}
                className="knowledge-select"
                style={{ height: 28 }}
                aria-label="outbox 状态"
              >
                <option value="">全部状态</option>
                <option value="dead_letter">死信</option>
                <option value="pending">待投递</option>
                <option value="processing">投递中</option>
                <option value="delivered">已送达</option>
              </select>
              <button
                type="button"
                className="knowledge-link-btn"
                onClick={() => void outboxListQuery.refetch()}
              >
                <RotateCcw size={11} /> 刷新
              </button>
              <Button
                variant="ghost"
                size="small"
                icon={<Trash2 size={12} />}
                disabled={cleanupMutation.isPending}
                onClick={handleCleanup}
              >
                清理过期
              </Button>
            </div>
          ) : undefined
        }
      >
        {!isAdmin ? (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', padding: '12px 0' }}>
            仅管理员可查看与重投 outbox 任务。
          </div>
        ) : (
          <>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
              {(['delivered', 'pending', 'processing', 'dead_letter'] as const).map((key) => {
                const cfg = OUTBOX_STATUS[key];
                return (
                  <span key={key} className="knowledge-stat-pill">
                    <span style={{ width: 6, height: 6, borderRadius: '50%', background: cfg.color }} />
                    {cfg.label} {outboxStats ? formatNumber(outboxStats[key]) : '—'}
                  </span>
                );
              })}
              {outboxStats && outboxStats.dead_letter > 0 && (
                <span className="knowledge-badge error">
                  <AlertTriangle size={11} /> 存在死信，请人工重投或排查
                </span>
              )}
            </div>
            {outboxListQuery.isLoading ? (
              <div style={{ padding: '16px 0', display: 'flex', justifyContent: 'center' }}>
                <Spin size="small" />
              </div>
            ) : outboxListQuery.isError ? (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--state-error)', padding: '10px 0' }}>
                加载 outbox 列表失败
                <button type="button" className="knowledge-link-btn" style={{ marginLeft: 8 }} onClick={() => void outboxListQuery.refetch()}>
                  重试
                </button>
              </div>
            ) : outboxItems.length === 0 ? (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', padding: '12px 0' }}>
                当前筛选条件下没有 outbox 记录
              </div>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-xs)' }}>
                  <thead>
                    <tr style={{ color: 'var(--color-text-tertiary)', textAlign: 'left' }}>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>操作幂等键</th>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>状态</th>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>重试</th>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>最近错误</th>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>更新时间</th>
                      <th style={{ padding: '6px 8px', fontWeight: 500 }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {outboxItems.map((item) => {
                      const cfg = OUTBOX_STATUS[item.status] ?? { color: '#6B7280', label: item.status };
                      return (
                        <tr key={item.id} style={{ borderTop: '1px solid var(--color-divider)' }}>
                          <td style={{ padding: '8px' }}>
                            <code className="mono" title={item.operation_id}>{truncateId(item.operation_id, 42)}</code>
                          </td>
                          <td style={{ padding: '8px' }}>
                            <StatusTag color={cfg.color} bg={`${cfg.color}1A`} label={cfg.label} size="small" />
                          </td>
                          <td style={{ padding: '8px', color: 'var(--color-text-secondary)' }}>
                            {item.retry_count}/{item.max_retries}
                          </td>
                          <td style={{ padding: '8px', color: item.last_error ? 'var(--state-error)' : 'var(--color-text-quaternary)', maxWidth: 260, wordBreak: 'break-word' }}>
                            {item.last_error ? truncateId(item.last_error, 70) : '—'}
                          </td>
                          <td style={{ padding: '8px', color: 'var(--color-text-tertiary)', whiteSpace: 'nowrap' }}>
                            <span title={formatDateTime(item.updated_at)}>{formatTimeAgo(item.updated_at)}</span>
                          </td>
                          <td style={{ padding: '8px' }}>
                            {item.status === 'dead_letter' ? (
                              <Button
                                variant="ghost"
                                size="small"
                                icon={<Clock3 size={12} />}
                                disabled={requeueMutation.isPending}
                                onClick={() => requeueMutation.mutate(item.id)}
                              >
                                重新投递
                              </Button>
                            ) : (
                              <span style={{ color: 'var(--color-text-quaternary)' }}>—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Panel>

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={selectedNodeId}
        open={selectedNodeId !== null}
        onClose={() => setSelectedNodeId(null)}
        onSelectNode={(id) => setSelectedNodeId(id)}
      />
    </div>
  );
}
