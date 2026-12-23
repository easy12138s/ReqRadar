import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Checkbox, Empty, Spin, Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useParams } from 'react-router-dom';
import { History, RotateCcw, Search } from 'lucide-react';
import { getKnowledgeChangelog, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeAuditItem, KnowledgeEntry } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { auditActionConfig } from '@/constants/statusMappings';
import { formatDateTime, formatTimeAgo, truncateId } from '@/utils/format';
import {
  auditItemSummary,
  getAuditActionLabel,
  getBatchTypeLabel,
  getKnowledgeTypeLabel,
} from '@/utils/knowledgeFormat';

export default function KnowledgeAuditPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const [actionFilter, setActionFilter] = useState('');
  const [keyword, setKeyword] = useState('');
  const [hideReindex, setHideReindex] = useState(true);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const auditQuery = useQuery({
    queryKey: ['knowledge-audit', projectId, 'all'],
    queryFn: () => getKnowledgeChangelog(projectId, { scope: 'all', limit: 200 }),
    enabled: !!projectId,
  });

  const knowledgeQuery = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
    enabled: !!projectId,
  });

  const nodeMap = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const item of knowledgeQuery.data?.items ?? []) {
      map.set(item.knowledge_id, item);
    }
    return map;
  }, [knowledgeQuery.data]);

  const items = useMemo(() => auditQuery.data?.items ?? [], [auditQuery.data]);
  const visibleItems = useMemo(
    () =>
      hideReindex
        ? items.filter((item) => !(item.action === 'update' && item.detail?.trigger === 'reindex'))
        : items,
    [items, hideReindex],
  );

  const actionOptions = useMemo(() => {
    const set = new Set<string>(Object.keys(auditActionConfig));
    for (const item of visibleItems) set.add(item.action);
    return Array.from(set);
  }, [visibleItems]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return visibleItems.filter((item) => {
      if (actionFilter && item.action !== actionFilter) return false;
      if (!kw) return true;
      const nodeTitle = item.target_id ? nodeMap.get(item.target_id)?.topic ?? '' : '';
      const haystack = [
        item.actor ?? '',
        item.action,
        item.target_id ?? '',
        item.operation_id ?? '',
        item.reason ?? '',
        nodeTitle,
        auditItemSummary(item),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(kw);
    });
  }, [visibleItems, actionFilter, keyword, nodeMap]);

  const actionCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const item of visibleItems) counts[item.action] = (counts[item.action] ?? 0) + 1;
    return counts;
  }, [visibleItems]);

  const columns: ColumnsType<KnowledgeAuditItem> = [
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 165,
      render: (value: string | null | undefined) => (
        <div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-primary)' }}>{formatDateTime(value)}</div>
          <div style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }}>{formatTimeAgo(value)}</div>
        </div>
      ),
    },
    {
      title: '操作',
      dataIndex: 'action',
      key: 'action',
      width: 120,
      render: (action: string) => {
        const cfg = auditActionConfig[action] ?? { color: '#6B7280', label: action };
        return <StatusTag color={cfg.color} bg={`${cfg.color}1A`} label={cfg.label} size="small" />;
      },
    },
    {
      title: '对象',
      key: 'target',
      width: 260,
      render: (_: unknown, record) => {
        const detail = record.detail ?? {};
        const isNode = record.target_type === 'node' && record.target_id;
        const isBatch = record.target_type === 'batch';
        const node = record.target_id ? nodeMap.get(record.target_id) : undefined;
        const nodeType = record.node_type || (typeof detail.node_type === 'string' ? detail.node_type : '');
        if (isNode) {
          const title =
            node?.topic ||
            (typeof detail.title === 'string' ? detail.title : '') ||
            truncateId(record.target_id!, 12);
          return (
            <button
              type="button"
              className="knowledge-link-btn"
              style={{ textAlign: 'left', maxWidth: '100%', display: 'inline-flex', alignItems: 'center', gap: 6 }}
              onClick={() => setSelectedNodeId(record.target_id!)}
              title="查看节点详情"
            >
              {nodeType && (
                <span style={{ fontSize: 10, color: 'var(--color-text-tertiary)', flexShrink: 0 }}>
                  {getKnowledgeTypeLabel(nodeType)}
                </span>
              )}
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 180 }}>
                {title}
              </span>
            </button>
          );
        }
        if (isBatch) {
          const batchType = typeof detail.batch_type === 'string' ? detail.batch_type : '';
          return (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
              <div>{batchType ? getBatchTypeLabel(batchType) : '审批批次'}</div>
              <code className="mono" style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }}>
                {record.target_id ? truncateId(record.target_id, 14) : '-'}
              </code>
            </div>
          );
        }
        if (record.target_type === 'project') {
          return <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>项目知识归档</span>;
        }
        return <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{record.target_type || '-'}</span>;
      },
    },
    {
      title: '操作者',
      dataIndex: 'actor',
      key: 'actor',
      width: 160,
      render: (actor: string | null | undefined) => (
        <span className="mono" style={{ fontSize: 11, color: 'var(--color-text-secondary)', wordBreak: 'break-all' }}>
          {actor ? truncateId(actor, 22) : '系统'}
        </span>
      ),
    },
    {
      title: '详情',
      key: 'detail',
      render: (_: unknown, record) => {
        let summary = auditItemSummary(record);
        if (summary === '更新知识节点' && record.target_id) {
          const node = nodeMap.get(record.target_id);
          if (node) summary = `更新「${node.topic}」`;
        }
        const reason = record.reason && !summary.includes(record.reason) ? record.reason : '';
        return (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
            <div>{summary}</div>
            {reason && <div style={{ color: 'var(--color-text-tertiary)', marginTop: 2 }}>原因：{reason}</div>}
            {record.operation_id && (
              <code className="mono" style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }}>
                {truncateId(record.operation_id, 28)}
              </code>
            )}
          </div>
        );
      },
    },
  ];

  if (auditQuery.isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  if (auditQuery.isError) {
    return (
      <div className="knowledge-panel" style={{ padding: '48px 0' }}>
        <Empty description="加载变更审计失败">
          <Button variant="primary" onClick={() => void auditQuery.refetch()}>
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
          <History size={12} /> 共 {visibleItems.length} 条变更
        </span>
        {Object.entries(actionCounts)
          .sort((a, b) => b[1] - a[1])
          .slice(0, 4)
          .map(([action, count]) => {
            const cfg = auditActionConfig[action] ?? { color: '#6B7280', label: action };
            return (
              <button
                key={action}
                type="button"
                className={`knowledge-stat-pill clickable${actionFilter === action ? ' active' : ''}`}
                onClick={() => setActionFilter(actionFilter === action ? '' : action)}
              >
                <span style={{ width: 6, height: 6, borderRadius: '50%', background: cfg.color }} />
                {cfg.label} {count}
              </button>
            );
          })}
      </div>

      <div className="knowledge-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 340 }}>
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
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="搜索对象 / 操作者 / 详情..."
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
            />
          </div>
          <select
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
            className="knowledge-select"
            aria-label="操作类型"
          >
            <option value="">全部操作</option>
            {actionOptions.map((action) => (
              <option key={action} value={action}>
                {getAuditActionLabel(action)}
              </option>
            ))}
          </select>
          <Checkbox
            checked={hideReindex}
            onChange={(e) => setHideReindex(e.target.checked)}
          >
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
              隐藏向量重建记录
            </span>
          </Checkbox>
          {(actionFilter || keyword || !hideReindex) && (
            <Button
              variant="ghost"
              size="small"
              icon={<RotateCcw size={13} />}
              onClick={() => {
                setActionFilter('');
                setKeyword('');
                setHideReindex(true);
              }}
            >
              清除筛选
            </Button>
          )}
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            显示 {filtered.length} / {visibleItems.length} 条
          </span>
        </div>
      </div>

      {filtered.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '48px 0' }}>
          <Empty description={visibleItems.length === 0 ? '暂无知识变更记录' : '没有符合筛选条件的变更记录'} />
        </div>
      ) : (
        <div className="knowledge-panel" style={{ padding: 0, overflow: 'hidden' }}>
          <Table<KnowledgeAuditItem>
            dataSource={filtered}
            columns={columns}
            rowKey="id"
            size="small"
            pagination={{ pageSize: 15, showSizeChanger: false, showTotal: (total) => `共 ${total} 条` }}
          />
        </div>
      )}

      <div className="knowledge-hint-bar" style={{ marginTop: 16 }}>
        <History size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1 }}>
          审计日志为 append-only 记录，覆盖提交、审批、写入、验证、替代、归档与向量重建等操作；点击节点对象可查看节点详情与关系。
        </span>
      </div>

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
