import { useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Modal, Spin, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useParams, useSearchParams } from 'react-router-dom';
import { AlertTriangle, ChevronLeft, ChevronRight, Eye, LayoutGrid, List, RotateCcw, Search, Sparkles, Trash2 } from 'lucide-react';
import { deprecateKnowledge, getProjectKnowledge, queryKnowledge } from '@/api/knowledge';
import type { FreshnessStatus, KnowledgeEntry, KnowledgeType } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { KnowledgeCard, KNOWLEDGE_PAGE_SIZE } from './KnowledgeDashboard';

const TABLE_PAGE_SIZE = 20;

export default function KnowledgeAssetsPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const view = searchParams.get('view') === 'table' ? 'table' : 'cards';

  const [search, setSearch] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState<KnowledgeType | ''>('');
  const [freshFilter, setFreshFilter] = useState<FreshnessStatus | ''>('');
  const [page, setPage] = useState(1);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => searchParams.get('node'));

  const pageSize = view === 'cards' ? KNOWLEDGE_PAGE_SIZE : TABLE_PAGE_SIZE;
  const searchActive = debouncedQuery.length > 0;

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(search.trim()), 320);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    setPage(1);
  }, [typeFilter, freshFilter, debouncedQuery, view]);

  useEffect(() => {
    const nodeFromQuery = searchParams.get('node');
    setSelectedNodeId(nodeFromQuery);
  }, [searchParams]);

  const openNode = (entry: KnowledgeEntry) => {
    setSelectedNodeId(entry.knowledge_id);
    const next = new URLSearchParams(searchParams);
    next.set('node', entry.knowledge_id);
    setSearchParams(next, { replace: true });
  };

  const closeNode = () => {
    setSelectedNodeId(null);
    const next = new URLSearchParams(searchParams);
    next.delete('node');
    setSearchParams(next, { replace: true });
  };

  const switchView = (nextView: 'cards' | 'table') => {
    const next = new URLSearchParams(searchParams);
    next.set('view', nextView);
    setSearchParams(next, { replace: true });
  };

  const listQuery = useQuery({
    queryKey: ['knowledge-assets', projectId, view, typeFilter, freshFilter, page, pageSize],
    queryFn: () =>
      getProjectKnowledge(projectId, {
        types: typeFilter || undefined,
        freshness: freshFilter || undefined,
        limit: pageSize,
        offset: (page - 1) * pageSize,
      }),
    enabled: !!projectId,
    placeholderData: keepPreviousData,
  });

  const searchQuery = useQuery({
    queryKey: ['knowledge-assets-search', projectId, debouncedQuery, typeFilter, freshFilter],
    queryFn: () =>
      queryKnowledge({
        project_id: projectId,
        query: debouncedQuery,
        knowledge_types: typeFilter ? [typeFilter] : undefined,
        freshness: freshFilter || undefined,
        top_k: 50,
      }),
    enabled: !!projectId && searchActive,
    placeholderData: keepPreviousData,
  });

  const deprecateMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) =>
      deprecateKnowledge(projectId, entry.knowledge_id, entry.knowledge_type, '知识资产页手动废弃'),
    onSuccess: () => {
      message.success('知识已废弃并归档');
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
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

  const listItems = useMemo(() => listQuery.data?.items ?? [], [listQuery.data]);
  const displayItems = useMemo(
    () => (searchActive ? searchQuery.data?.items ?? [] : listItems),
    [searchActive, searchQuery.data, listItems],
  );
  const totalCount = searchActive ? displayItems.length : (listQuery.data?.total ?? listItems.length);
  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));

  const stats = useMemo(() => {
    const summary = listQuery.data?.freshness_summary ?? {};
    const countBy = (freshness: FreshnessStatus) =>
      typeof summary[freshness] === 'number'
        ? summary[freshness]
        : listItems.filter((entry) => entry.freshness === freshness).length;
    return {
      total: listQuery.data?.total ?? listItems.length,
      active: countBy('active'),
      superseded: countBy('superseded'),
      deprecated: countBy('deprecated'),
      stale: countBy('stale'),
      conflicted: countBy('conflicted'),
    };
  }, [listItems, listQuery.data]);

  const clearFilters = () => {
    setSearch('');
    setDebouncedQuery('');
    setTypeFilter('');
    setFreshFilter('');
    setPage(1);
  };

  const loading = searchActive ? searchQuery.isLoading && !searchQuery.data : listQuery.isLoading;
  const searching = searchActive && searchQuery.isFetching;
  const hasClientFilter = Boolean(typeFilter || freshFilter || search);

  const columns: ColumnsType<KnowledgeEntry> = [
    {
      title: '主题',
      dataIndex: 'topic',
      key: 'topic',
      ellipsis: true,
      render: (topic: string, record) => (
        <button
          type="button"
          onClick={() => openNode(record)}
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
      render: (type: KnowledgeType) => {
        const cfg = knowledgeTypeConfig[type];
        return <StatusTag color={cfg?.color ?? '#6B7280'} bg={`${cfg?.color ?? '#6B7280'}1A`} label={cfg?.label ?? type} size="small" />;
      },
    },
    {
      title: '状态',
      dataIndex: 'freshness',
      key: 'freshness',
      width: 96,
      render: (freshness: keyof typeof freshnessConfig) => {
        const cfg = freshnessConfig[freshness];
        return <StatusTag color={cfg?.color ?? '#6B7280'} bg={cfg?.bg ?? 'rgba(107,114,128,0.1)'} label={cfg?.label ?? freshness} size="small" />;
      },
    },
    {
      title: '置信度',
      dataIndex: 'confidence',
      key: 'confidence',
      width: 82,
      render: (value: number) => <span style={{ fontSize: 'var(--text-xs)' }}>{formatConfidence(value ?? 0)}</span>,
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
      render: (value: number | undefined) => <span style={{ fontSize: 'var(--text-xs)' }}>{value != null ? `v${value}` : '-'}</span>,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 150,
      render: (value: string) => <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatDateTime(value)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 178,
      render: (_: unknown, record) => (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <Button variant="ghost" size="small" icon={<Eye size={12} />} onClick={() => openNode(record)}>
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

  if (loading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 16 }}>
        <button
          type="button"
          className={`knowledge-stat-pill clickable${freshFilter === '' ? ' active' : ''}`}
          onClick={() => setFreshFilter('')}
        >
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--color-text-secondary)' }} />
          共 {stats.total} 条
        </button>
        {(['active', 'superseded', 'deprecated', 'stale', 'conflicted'] as FreshnessStatus[]).map((key) => {
          const cfg = freshnessConfig[key];
          return (
            <button
              key={key}
              type="button"
              className={`knowledge-stat-pill clickable${freshFilter === key ? ' active' : ''}`}
              onClick={() => setFreshFilter(freshFilter === key ? '' : key)}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: cfg.color }} />
              {cfg.label} {stats[key]}
            </button>
          );
        })}
      </div>

      <div className="knowledge-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative', flex: '1 1 260px', maxWidth: 420 }}>
            {searching ? (
              <span style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', display: 'inline-flex' }}>
                <Spin size="small" />
              </span>
            ) : (
              <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
            )}
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索知识标题或内容（语义 + 全文 + 精确）..."
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
              aria-label="搜索知识资产"
            />
          </div>
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as KnowledgeType | '')}
            className="knowledge-select"
            aria-label="知识类型"
          >
            <option value="">全部类型</option>
            {(Object.entries(knowledgeTypeConfig) as [KnowledgeType, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>{cfg.label}</option>
            ))}
          </select>
          <select
            value={freshFilter}
            onChange={(e) => setFreshFilter(e.target.value as FreshnessStatus | '')}
            className="knowledge-select"
            aria-label="新鲜度"
          >
            <option value="">全部状态</option>
            {(Object.entries(freshnessConfig) as [FreshnessStatus, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>{cfg.label}</option>
            ))}
          </select>
          {hasClientFilter && (
            <Button variant="ghost" size="small" icon={<RotateCcw size={13} />} onClick={clearFilters}>
              清除筛选
            </Button>
          )}
          <div role="group" aria-label="知识资产视图" style={{ display: 'inline-flex', border: '1px solid var(--color-border)', borderRadius: 6, overflow: 'hidden' }}>
            <button
              type="button"
              aria-pressed={view === 'cards'}
              onClick={() => switchView('cards')}
              style={viewButtonStyle(view === 'cards')}
            >
              <LayoutGrid size={13} /> 卡片
            </button>
            <button
              type="button"
              aria-pressed={view === 'table'}
              onClick={() => switchView('table')}
              style={viewButtonStyle(view === 'table')}
            >
              <List size={13} /> 表格
            </button>
          </div>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            {searchActive
              ? `找到 ${displayItems.length} 条相关结果`
              : totalCount > 0
                ? `第 ${(page - 1) * pageSize + 1}-${Math.min(page * pageSize, totalCount)} 条 / 共 ${totalCount} 条`
                : '共 0 条'}
          </span>
        </div>
        {searchActive && (
          <div style={{ marginTop: 8, display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            <Sparkles size={12} color="var(--rr-accent)" />
            已启用混合检索：按融合排序 rank_score 展示，不按原始 score 重排
          </div>
        )}
      </div>

      {searchActive && searchQuery.data?.degraded && (
        <div className="knowledge-banner warning" style={{ marginBottom: 16 }}>
          <AlertTriangle size={15} style={{ flexShrink: 0 }} />
          <span>语义检索已降级{searchQuery.data.degraded_reason ? `：${searchQuery.data.degraded_reason}` : '，当前仅使用可用引擎结果'}。</span>
        </div>
      )}

      {displayItems.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description={searchActive ? `没有找到与“${debouncedQuery}”相关的知识` : '暂无符合条件的知识资产'}>
            {hasClientFilter && <Button variant="primary" onClick={clearFilters}>清除筛选</Button>}
          </Empty>
        </div>
      ) : view === 'cards' ? (
        <div className="knowledge-entry-grid">
          {displayItems.map((entry) => (
            <KnowledgeCard key={entry.knowledge_id} entry={entry} searchActive={searchActive} onOpen={openNode} />
          ))}
        </div>
      ) : (
        <div className="knowledge-panel" style={{ padding: 0, overflow: 'hidden' }}>
          <Table<KnowledgeEntry>
            dataSource={displayItems}
            columns={columns}
            rowKey="knowledge_id"
            size="small"
            pagination={searchActive ? false : {
              pageSize,
              current: page,
              total: totalCount,
              showSizeChanger: false,
              onChange: setPage,
              showTotal: (total) => `共 ${total} 条`,
            }}
          />
        </div>
      )}

      {!searchActive && view === 'cards' && totalPages > 1 && (
        <div className="knowledge-pagination">
          <button type="button" className="knowledge-page-btn" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} aria-label="上一页">
            <ChevronLeft size={14} /> 上一页
          </button>
          <span className="knowledge-page-info">第 {page} / {totalPages} 页</span>
          <button type="button" className="knowledge-page-btn" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} aria-label="下一页">
            下一页 <ChevronRight size={14} />
          </button>
        </div>
      )}

      {searchActive && (
        <div style={{ marginTop: 8, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          搜索结果按相关度展示；切换卡片 / 表格视图不会丢失当前搜索与筛选条件。
        </div>
      )}

      <div className="knowledge-hint-bar" style={{ marginTop: 16 }}>
        <Sparkles size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1 }}>
          卡片视图用于浏览与发现，表格视图用于管理与批量检查；两种视图共享搜索、类型、新鲜度筛选与知识详情抽屉。
        </span>
      </div>

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={selectedNodeId}
        open={selectedNodeId !== null}
        onClose={closeNode}
        onSelectNode={(id) => {
          setSelectedNodeId(id);
          const next = new URLSearchParams(searchParams);
          next.set('node', id);
          setSearchParams(next, { replace: true });
        }}
      />
    </div>
  );
}

function viewButtonStyle(active: boolean): React.CSSProperties {
  return {
    display: 'inline-flex',
    alignItems: 'center',
    gap: 4,
    padding: '6px 10px',
    border: 'none',
    background: active ? 'var(--color-bg-tertiary)' : 'transparent',
    color: active ? 'var(--color-text-primary)' : 'var(--color-text-secondary)',
    fontSize: 12,
    fontWeight: active ? 600 : 400,
    cursor: 'pointer',
  };
}
