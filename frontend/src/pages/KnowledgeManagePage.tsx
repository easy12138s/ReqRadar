import { useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, message, Table, Empty, Spin } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ArrowLeft, Trash2, RefreshCw } from 'lucide-react';
import { getProjectKnowledge, deprecateKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry, KnowledgeType } from '@/types';
import { knowledgeTypeConfig, freshnessConfig } from '@/constants/statusMappings';
import { formatDateTime } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

/** 知识管理页：浏览、筛选并废弃项目 L3 知识 */
export default function KnowledgeManagePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<string>('');

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId!),
    enabled: !!projectId,
  });

  const items = useMemo(() => data?.items ?? [], [data]);
  const filtered = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return items.filter((item) => {
      if (typeFilter && item.knowledge_type !== typeFilter) return false;
      if (kw && !`${item.topic} ${item.content}`.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [items, search, typeFilter]);

  const deprecateMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) =>
      deprecateKnowledge(projectId!, entry.knowledge_id, entry.knowledge_type, '管理页手动废弃'),
    onSuccess: () => {
      message.success('知识已废弃');
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : '废弃失败，请稍后重试';
      message.error(msg);
    },
  });

  const handleDeprecate = (entry: KnowledgeEntry) => {
    Modal.confirm({
      title: '废弃知识',
      content: `确定废弃「${entry.topic}」吗？废弃后不再作为活跃知识展示。`,
      okText: '废弃',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deprecateMutation.mutateAsync(entry),
    });
  };

  const columns: ColumnsType<KnowledgeEntry> = [
    {
      title: '主题',
      dataIndex: 'topic',
      key: 'topic',
      ellipsis: true,
      render: (topic: string, record) => (
        <div>
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>{topic}</div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 360 }}>
            {record.content}
          </div>
        </div>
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
      width: 100,
      render: (f: keyof typeof freshnessConfig) => {
        const cfg = freshnessConfig[f];
        return <StatusTag color={cfg?.color ?? '#6B7280'} bg={`${cfg?.color ?? '#6B7280'}1A`} label={cfg?.label ?? f} size="small" />;
      },
    },
    {
      title: '置信度',
      dataIndex: 'confidence',
      key: 'confidence',
      width: 90,
      render: (v: number) => <span>{Math.round((v ?? 0) * 100)}%</span>,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 170,
      render: (t: string) => <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatDateTime(t)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_: unknown, record) => (
        <Button
          variant="danger"
          size="small"
          icon={<Trash2 size={12} />}
          disabled={record.freshness === 'deprecated' || deprecateMutation.isPending}
          onClick={() => handleDeprecate(record)}
        >
          废弃
        </Button>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="知识管理"
        subtitle={projectId ? `项目 ${projectId}` : undefined}
        back
        backTo={projectId ? `/knowledge/${projectId}` : '/knowledge'}
        actions={
          <Button variant="ghost" size="small" icon={<RefreshCw size={14} />} onClick={() => { void refetch(); }}>
            刷新
          </Button>
        }
      />
      <div style={{ display: 'flex', gap: '8px', marginBottom: '16px', flexWrap: 'wrap' }}>
        <input
          type="text"
          placeholder="搜索主题或内容..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ flex: 1, minWidth: 200, height: 34, padding: '0 10px', border: '1px solid var(--color-border)', borderRadius: 5, fontSize: 'var(--text-sm)' }}
        />
        <select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          style={{ height: 34, padding: '0 10px', border: '1px solid var(--color-border)', borderRadius: 5, fontSize: 'var(--text-sm)', background: '#fff' }}
        >
          <option value="">全部类型</option>
          {Object.entries(knowledgeTypeConfig).map(([key, cfg]) => (
            <option key={key} value={key}>{cfg.label}</option>
          ))}
        </select>
        <Button variant="ghost" onClick={() => navigate(projectId ? `/knowledge/${projectId}` : '/knowledge')}>
          <ArrowLeft size={14} /> 返回知识库
        </Button>
      </div>
      {isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '60px 0' }}><Spin /></div>
      ) : isError ? (
        <div style={{ padding: '40px 0', background: '#fff', border: '1px solid var(--color-border)', borderRadius: 8 }}>
          <Empty description="加载知识列表失败" />
        </div>
      ) : filtered.length === 0 ? (
        <div style={{ padding: '40px 0', background: '#fff', border: '1px solid var(--color-border)', borderRadius: 8 }}>
          <Empty description="暂无可管理的知识条目" />
        </div>
      ) : (
        <div style={{ background: '#fff', border: '1px solid var(--color-border)', borderRadius: 8, overflow: 'hidden' }}>
          <Table<KnowledgeEntry>
            dataSource={filtered}
            columns={columns}
            rowKey="knowledge_id"
            size="small"
            pagination={{ pageSize: 15, showSizeChanger: false }}
          />
        </div>
      )}
    </div>
  );
}
