import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useParams } from 'react-router-dom';
import { Empty, Modal, Spin, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Eye, RotateCcw, Search, Trash2 } from 'lucide-react';
import { deprecateKnowledge, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry, KnowledgeType } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

/** 知识管理页：浏览、筛选、查看并废弃项目长期知识 */
export default function KnowledgeManagePage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<string>('');
  const [freshFilter, setFreshFilter] = useState<string>('');
  const [page, setPage] = useState(1);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
    enabled: !!projectId,
  });

  const items = useMemo(() => data?.items ?? [], [data]);
  const filtered = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return items.filter((item) => {
      if (typeFilter && item.knowledge_type !== typeFilter) return false;
      if (freshFilter && item.freshness !== freshFilter) return false;
      if (kw && !`${item.topic} ${item.content}`.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [items, search, typeFilter, freshFilter]);

  const deprecateMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) =>
      deprecateKnowledge(projectId, entry.knowledge_id, entry.knowledge_type, '管理页手动废弃'),
    onSuccess: () => {
      message.success('知识已废弃并归档');
      invalidateProjectKnowledge(queryClient, projectId);
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      const msg =
        typeof detail === 'string'
          ? detail
          : detail && typeof detail === 'object' && 'error' in detail
            ? (detail as { error?: { message?: string } }).error?.message ?? '废弃失败，请稍后重试'
            : '废弃失败，请稍后重试';
      message.error(msg);
    },
  });

  const handleDeprecate = (entry: KnowledgeEntry) => {
    Modal.confirm({
      title: '废弃知识',
      content: `确定废弃「${entry.topic}」吗？废弃后知识将归档并保留审计记录，不再作为活跃知识展示。`,
      okText: '废弃',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await deprecateMutation.mutateAsync(entry);
        } catch {
          // 错误提示已由 mutation onError 统一展示
        }
      },
    });
  };

  const columns: ColumnsType<KnowledgeEntry> = [
    {
      title: '主题',
      dataIndex: 'topic',
      key: 'topic',
      ellipsis: true,
      render: (topic: string, record) => (
        <button
          type="button"
          onClick={() => setSelectedNodeId(record.knowledge_id)}
          style={{
            display: 'block',
            width: '100%',
            textAlign: 'left',
            background: 'transparent',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {topic}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 380 }}>
            {record.content_preview || record.content}
          </div>
        </button>
      ),
    },
    {
      title: '类型',
      dataIndex: 'knowledge_type',
      key: 'knowledge_type',
      width: 100,
      render: (t: KnowledgeType) => {
        const cfg = knowledgeTypeConfig[t];
        return <StatusTag color={cfg?.color ?? '#6B7280'} bg={`${cfg?.color ?? '#6B7280'}1A`} label={cfg?.label ?? t} size="small" />;
      },
    },
    {
      title: '状态',
      dataIndex: 'freshness',
      key: 'freshness',
      width: 96,
      render: (f: keyof typeof freshnessConfig) => {
        const cfg = freshnessConfig[f];
        return <StatusTag color={cfg?.color ?? '#6B7280'} bg={cfg?.bg ?? 'rgba(107,114,128,0.1)'} label={cfg?.label ?? f} size="small" />;
      },
    },
    {
      title: '置信度',
      dataIndex: 'confidence',
      key: 'confidence',
      width: 82,
      render: (v: number) => <span style={{ fontSize: 'var(--text-xs)' }}>{formatConfidence(v ?? 0)}</span>,
    },
    {
      title: '向量',
      dataIndex: 'vector_ready',
      key: 'vector_ready',
      width: 76,
      render: (ready: boolean | undefined) => (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11, color: ready ? 'var(--state-success)' : 'var(--color-text-tertiary)' }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: ready ? 'var(--state-success)' : 'var(--color-text-quaternary)' }} />
          {ready ? '就绪' : '未生成'}
        </span>
      ),
    },
    {
      title: '版本',
      dataIndex: 'version',
      key: 'version',
      width: 62,
      render: (v: number | undefined) => <span style={{ fontSize: 'var(--text-xs)' }}>{v != null ? `v${v}` : '-'}</span>,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 150,
      render: (t: string) => <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatDateTime(t)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 178,
      render: (_: unknown, record) => (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <Button
            variant="ghost"
            size="small"
            icon={<Eye size={12} />}
            onClick={() => setSelectedNodeId(record.knowledge_id)}
          >
            查看
          </Button>
          <Button
            variant="danger"
            size="small"
            icon={<Trash2 size={12} />}
            disabled={record.freshness === 'deprecated' || deprecateMutation.isPending}
            onClick={() => handleDeprecate(record)}
          >
            废弃
          </Button>
        </div>
      ),
    },
  ];

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div>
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
              placeholder="搜索主题或内容..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
            />
          </div>
          <select
            value={typeFilter}
            onChange={(e) => {
              setTypeFilter(e.target.value);
              setPage(1);
            }}
            className="knowledge-select"
            aria-label="知识类型"
          >
            <option value="">全部类型</option>
            {(Object.entries(knowledgeTypeConfig) as [string, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>
                {cfg.label}
              </option>
            ))}
          </select>
          <select
            value={freshFilter}
            onChange={(e) => {
              setFreshFilter(e.target.value);
              setPage(1);
            }}
            className="knowledge-select"
            aria-label="新鲜度"
          >
            <option value="">全部状态</option>
            {(Object.entries(freshnessConfig) as [string, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>
                {cfg.label}
              </option>
            ))}
          </select>
          {(search || typeFilter || freshFilter) && (
            <Button
              variant="ghost"
              size="small"
              icon={<RotateCcw size={13} />}
              onClick={() => {
                setSearch('');
                setTypeFilter('');
                setFreshFilter('');
                setPage(1);
              }}
            >
              清除筛选
            </Button>
          )}
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            显示 {filtered.length} / {items.length} 条
          </span>
        </div>
      </div>

      {isError ? (
        <div className="knowledge-panel" style={{ padding: '48px 0' }}>
          <Empty description="加载知识列表失败">
            <Button variant="primary" onClick={() => void refetch()}>
              重试
            </Button>
          </Empty>
        </div>
      ) : filtered.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '48px 0' }}>
          <Empty description={items.length === 0 ? '暂无可管理的知识条目' : '没有符合筛选条件的知识条目'} />
        </div>
      ) : (
        <div className="knowledge-panel" style={{ padding: 0, overflow: 'hidden' }}>
          <Table<KnowledgeEntry>
            dataSource={filtered}
            columns={columns}
            rowKey="knowledge_id"
            size="small"
            pagination={{
              pageSize: 15,
              current: page,
              showSizeChanger: false,
              onChange: (nextPage) => setPage(nextPage),
              showTotal: (total) => `共 ${total} 条`,
            }}
          />
        </div>
      )}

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
