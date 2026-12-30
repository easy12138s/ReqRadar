import { useEffect, useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Checkbox, Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { RotateCcw, Search } from 'lucide-react';
import { getKnowledgeChangelog, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeAuditItem, KnowledgeEntry } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import JsonViewer from '@/components/ui/JsonViewer';
import { auditActionConfig } from '@/constants/statusMappings';
import { useAuth } from '@/context/AuthContext';
import { formatDateTime, formatTimeAgo, isLikelyUuid, shortId, summarizeValue } from '@/utils/format';
import { auditItemSummary, getAuditActionLabel, getBatchTypeLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';

export default function KnowledgeAuditPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const actionFilter = searchParams.get('action') ?? '';
  const q = searchParams.get('q') ?? '';
  const hideReindex = searchParams.get('hide_vector') !== '0';
  const nodeId = searchParams.get('node');
  const [keywordInput, setKeywordInput] = useState(q);

  useEffect(() => { setKeywordInput(q); }, [q]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const trimmed = keywordInput.trim();
      if (trimmed === q) return;
      const next = new URLSearchParams(searchParams);
      if (trimmed) next.set('q', trimmed); else next.delete('q');
      next.delete('node');
      setSearchParams(next, { replace: true });
    }, 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keywordInput]);

  const updateParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (value == null || value === '') next.delete(key); else next.set(key, value);
    next.delete('node');
    setSearchParams(next, { replace: true });
  };

  const auditQuery = useQuery({ queryKey: ['knowledge-audit', projectId, 'all'], queryFn: () => getKnowledgeChangelog(projectId, { scope: 'all', limit: 200 }), enabled: !!projectId, retry: false });
  const knowledgeQuery = useQuery({ queryKey: ['knowledge', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 200 }), enabled: !!projectId, retry: false });

  const nodeMap = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const item of knowledgeQuery.data?.items ?? []) map.set(item.knowledge_id ?? item.id ?? '', item);
    return map;
  }, [knowledgeQuery.data]);
  const items = useMemo(() => auditQuery.data?.items ?? [], [auditQuery.data]);
  const visibleItems = useMemo(() => hideReindex ? items.filter((item) => !(item.action === 'update' && item.detail?.trigger === 'reindex')) : items, [items, hideReindex]);
  const actionOptions = useMemo(() => Array.from(new Set([...Object.keys(auditActionConfig), ...visibleItems.map((i) => i.action)])), [visibleItems]);
  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase();
    return visibleItems.filter((item) => {
      if (actionFilter && item.action !== actionFilter) return false;
      if (!kw) return true;
      const nodeTitle = item.target_id ? nodeMap.get(item.target_id)?.topic ?? '' : '';
      return [item.actor ?? '', item.action, getAuditActionLabel(item.action), item.target_id ?? '', item.operation_id ?? '', item.reason ?? '', nodeTitle, auditItemSummary(item)].join(' ').toLowerCase().includes(kw);
    });
  }, [visibleItems, actionFilter, q, nodeMap]);

  const openNode = (id: string) => {
    const next = new URLSearchParams(searchParams);
    next.set('node', id);
    setSearchParams(next, { replace: true });
  };
  const closeNode = () => {
    const next = new URLSearchParams(searchParams);
    next.delete('node');
    setSearchParams(next, { replace: true });
  };

  const columns: ColumnsType<KnowledgeAuditItem> = [
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'time',
      width: 148,
      render: (value: string | null | undefined) => (
        <div><div style={{ fontSize: 'var(--text-xs)', whiteSpace: 'nowrap' }}>{formatDateTime(value)}</div><div className="rr-muted">{formatTimeAgo(value)}</div></div>
      ),
    },
    {
      title: '动作',
      dataIndex: 'action',
      key: 'action',
      width: 106,
      render: (action: string) => {
        const tone = action === 'approve' || action === 'verify' ? 'success' : action === 'reject' || action === 'archive_project' ? 'error' : action === 'archive' || action === 'supersede' ? 'warning' : action === 'write' ? 'accent' : 'info';
        return <StatusBadge label={getAuditActionLabel(action)} tone={tone} size="small" />;
      },
    },
    {
      title: '对象',
      key: 'target',
      width: 240,
      render: (_: unknown, record) => {
        const detail = record.detail ?? {};
        const nodeType = record.node_type || (typeof detail.node_type === 'string' ? detail.node_type : '');
        if (record.target_type === 'node' && record.target_id) {
          const node = nodeMap.get(record.target_id);
          const title = node?.topic || (typeof detail.title === 'string' ? detail.title : '') || `节点 ${shortId(record.target_id, 12)}`;
          return (
            <button type="button" className="knowledge-link-btn" style={{ textAlign: 'left', display: 'inline-flex', alignItems: 'center', gap: 6, maxWidth: '100%' }} onClick={() => openNode(record.target_id!)} title="查看节点详情">
              {nodeType && <StatusBadge label={getKnowledgeTypeLabel(nodeType)} tone="neutral" size="small" />}
              <span className="rr-truncate" style={{ maxWidth: 170 }}>{title}</span>
            </button>
          );
        }
        if (record.target_type === 'batch') {
          const batchType = typeof detail.batch_type === 'string' ? detail.batch_type : '';
          return <div className="rr-muted">{batchType ? getBatchTypeLabel(batchType) : '审批批次'}</div>;
        }
        if (record.target_type === 'project') return <span className="rr-muted">项目知识归档</span>;
        return <span className="rr-muted">{record.target_type || '—'}</span>;
      },
    },
    {
      title: '操作者',
      dataIndex: 'actor',
      key: 'actor',
      width: 150,
      render: (actor: string | null | undefined) => {
        const label = actor
          ? (actor === user?.user_id ? user.username : isLikelyUuid(actor) ? `用户 ${shortId(actor, 8)}` : actor)
          : '系统';
        return <span className="rr-truncate" style={{ display: 'block', maxWidth: 140 }} title={label}>{label}</span>;
      },
    },
    {
      title: '详情',
      key: 'detail',
      width: 280,
      render: (_: unknown, record) => {
        let summary = auditItemSummary(record);
        if (summary === '更新知识节点' && record.target_id) {
          const node = nodeMap.get(record.target_id);
          if (node) summary = `更新「${node.topic}」`;
        }
        const reason = record.reason && !summary.includes(record.reason) ? record.reason : '';
        return (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <div className="rr-clamp-2" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>{summarizeValue(summary, 140)}</div>
            {reason && <div className="rr-muted">原因：{reason}</div>}
            {record.operation_id && <span className="mono rr-muted" title={record.operation_id}>{shortId(record.operation_id, 16)}</span>}
            {record.detail && Object.keys(record.detail).length > 0 && (
              <JsonViewer value={record.detail} summary="查看技术详情" maxLines={4} />
            )}
          </div>
        );
      },
    },
  ];

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader level={2} title="变更记录" subtitle="追溯谁在什么时候对哪个知识对象做了什么操作。" />}

      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 340 }}>
            <Search size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input className="knowledge-input" style={{ width: '100%', paddingLeft: 30 }} placeholder="搜索对象、操作者或详情…" value={keywordInput} onChange={(e) => setKeywordInput(e.target.value)} aria-label="搜索变更记录" />
          </div>
          <select className="knowledge-select" value={actionFilter} onChange={(e) => updateParam('action', e.target.value)} aria-label="动作筛选">
            <option value="">全部动作</option>
            {actionOptions.map((action) => <option key={action} value={action}>{getAuditActionLabel(action)}</option>)}
          </select>
          <Checkbox checked={hideReindex} onChange={(e) => updateParam('hide_vector', e.target.checked ? null : '0')}>隐藏向量重建</Checkbox>
          {(actionFilter || q || !hideReindex) && <Button variant="secondary" size="sm" icon={<RotateCcw size={12} />} onClick={() => { setKeywordInput(''); const next = new URLSearchParams(); if (nodeId) next.set('node', nodeId); setSearchParams(next, { replace: true }); }}>清除筛选</Button>}
          <span className="rr-muted" style={{ marginLeft: 'auto' }}>显示 {filtered.length} / {visibleItems.length} 条</span>
        </div>
      </div>

      <div className="rr-panel rr-panel--flush">
        {auditQuery.isLoading ? (
          <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div>
        ) : auditQuery.isError ? (
          <ErrorState title="变更记录加载失败" description="暂时无法获取审计记录，请稍后重试。" onRetry={() => void auditQuery.refetch()} />
        ) : filtered.length === 0 ? (
          <EmptyState title={visibleItems.length === 0 ? '暂无知识变更记录' : '没有符合筛选条件的变更记录'} description={visibleItems.length === 0 ? '审批、写入或更新知识后会在这里留下审计记录。' : '可清除筛选查看全部变更。'} actions={visibleItems.length > 0 ? <Button variant="secondary" size="sm" onClick={() => { setKeywordInput(''); setSearchParams(new URLSearchParams(), { replace: true }); }}>清除筛选</Button> : undefined} />
        ) : (
          <Table<KnowledgeAuditItem> dataSource={filtered} columns={columns} rowKey="id" size="small" scroll={{ x: 960 }} pagination={{ pageSize: 15, showSizeChanger: false, showTotal: (total) => `共 ${total} 条` }} />
        )}
      </div>

      <NodeDetailDrawer projectId={projectId} nodeId={nodeId} open={!!nodeId} onClose={closeNode} onSelectNode={openNode} />
    </div>
  );
}
