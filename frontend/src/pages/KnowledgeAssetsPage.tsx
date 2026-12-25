import { useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Input, Modal, Spin, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useParams, useSearchParams } from 'react-router-dom';
import { AlertTriangle, ChevronLeft, ChevronRight, Eye, FileUp, LayoutGrid, List, RotateCcw, Search, Sparkles, Trash2 } from 'lucide-react';
import { deprecateKnowledge, getProjectKnowledge, queryKnowledge } from '@/api/knowledge';
import { submitNodeCreate } from '@/api/cognition';
import { importRequirementArchive, previewRequirementArchive } from '@/api/projects';
import type { RequirementArchivePreview } from '@/api/projects';
import type { FreshnessStatus, KnowledgeEntry, KnowledgeType } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { KnowledgeCard, KNOWLEDGE_PAGE_SIZE } from './KnowledgeDashboard';

const TABLE_PAGE_SIZE = 20;

export default function KnowledgeAssetsPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [searchParams, setSearchParams] = useSearchParams();
  const view = searchParams.get('view') === 'table' ? 'table' : 'cards';

  const [search, setSearch] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState<KnowledgeType | ''>('');
  const [freshFilter, setFreshFilter] = useState<FreshnessStatus | ''>('');
  const [page, setPage] = useState(1);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => searchParams.get('node'));
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const [archivePreview, setArchivePreview] = useState<RequirementArchivePreview | null>(null);
  const [archivePublish, setArchivePublish] = useState(true);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [createBusy, setCreateBusy] = useState(false);
  const [createForm, setCreateForm] = useState({
    entity_type: 'Glossary',
    title: '',
    content: '',
    propertiesJson: '{}',
    tags: '',
  });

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

  const handleArchiveFile = async (file: File | null) => {
    setArchiveFile(file);
    setArchivePreview(null);
    if (!file) return;
    setArchiveBusy(true);
    try {
      const preview = await previewRequirementArchive(projectId, file);
      setArchivePreview(preview);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '需求归档解析失败');
    } finally {
      setArchiveBusy(false);
    }
  };

  const handleArchiveImport = async () => {
    if (!archiveFile) return;
    setArchiveBusy(true);
    try {
      const result = await importRequirementArchive(projectId, archiveFile, archivePublish);
      message.success(
        `需求归档导入完成：新增/更新 ${result.summary.created}，未变化 ${result.summary.unchanged}` +
          (archivePublish ? `，已发布 ${result.summary.published}` : ''),
      );
      setArchiveOpen(false);
      setArchiveFile(null);
      setArchivePreview(null);
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '需求归档导入失败');
    } finally {
      setArchiveBusy(false);
    }
  };

  const handleCreateKnowledge = async () => {
    setCreateBusy(true);
    try {
      let properties: Record<string, unknown> = {};
      try {
        const parsed = JSON.parse(createForm.propertiesJson || '{}');
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
          properties = parsed as Record<string, unknown>;
        } else {
          throw new Error('properties 必须是 JSON 对象');
        }
      } catch (err) {
        throw new Error(err instanceof Error ? `properties JSON 不合法: ${err.message}` : 'properties JSON 不合法');
      }
      const tags = createForm.tags
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean);
      if (!createForm.title.trim()) {
        throw new Error('标题不能为空');
      }
      await submitNodeCreate(projectId, {
        entity_type: createForm.entity_type,
        title: createForm.title.trim(),
        content: createForm.content.trim(),
        properties,
        tags,
      });
      message.success('知识候选已提交，等待审批或已按规则生效');
      setCreateOpen(false);
      setCreateForm({ entity_type: 'Glossary', title: '', content: '', propertiesJson: '{}', tags: '' });
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      const msg =
        typeof detail === 'string'
          ? detail
          : detail && typeof detail === 'object' && 'error' in detail
            ? (detail as { error?: { message?: string } }).error?.message
            : err instanceof Error
              ? err.message
              : '创建知识失败';
      message.error(msg ?? '创建知识失败');
    } finally {
      setCreateBusy(false);
    }
  };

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
          {capabilities.canWrite && (
            <>
              <Button variant="ghost" size="small" icon={<FileUp size={13} />} onClick={() => setArchiveOpen(true)}>
                导入需求归档
              </Button>
              <Button variant="ghost" size="small" onClick={() => setCreateOpen(true)}>
                新增知识
              </Button>
            </>
          )}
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

      <Modal
        title="新增知识候选"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => void handleCreateKnowledge()}
        okText="提交候选"
        cancelText="取消"
        confirmLoading={createBusy}
        width={640}
      >
        <div style={{ display: 'grid', gap: 10 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              知识类型
              <select
                className="knowledge-select"
                value={createForm.entity_type}
                onChange={(e) => setCreateForm({ ...createForm, entity_type: e.target.value })}
              >
                <option value="Glossary">术语 Glossary</option>
                <option value="ModuleProfile">模块画像 ModuleProfile</option>
                <option value="Constraint">约束 Constraint</option>
                <option value="Decision">决策 Decision</option>
                <option value="DesignIntent">设计意图 DesignIntent</option>
                <option value="Pitfall">踩坑 Pitfall</option>
                <option value="Risk">风险 Risk</option>
                <option value="Solution">方案 Solution</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              标题
              <Input
                size="small"
                value={createForm.title}
                onChange={(e) => setCreateForm({ ...createForm, title: e.target.value })}
              />
            </label>
          </div>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            正文内容
            <Input.TextArea
              rows={4}
              value={createForm.content}
              onChange={(e) => setCreateForm({ ...createForm, content: e.target.value })}
            />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            类型属性 JSON（如 ModuleProfile 需 module_name/responsibility；Requirement 需 priority/module）
            <Input.TextArea
              rows={3}
              value={createForm.propertiesJson}
              onChange={(e) => setCreateForm({ ...createForm, propertiesJson: e.target.value })}
            />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            标签（逗号分隔）
            <Input
              size="small"
              value={createForm.tags}
              onChange={(e) => setCreateForm({ ...createForm, tags: e.target.value })}
            />
          </label>
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>
            提交后进入现有审批流；重要/关键且缺证据的候选需要人工审批。
          </div>
        </div>
      </Modal>

      <Modal
        title="导入需求归档（Markdown zip）"
        open={archiveOpen}
        onCancel={() => {
          setArchiveOpen(false);
          setArchiveFile(null);
          setArchivePreview(null);
        }}
        okText={archivePublish ? '导入并发布' : '导入为草稿'}
        cancelText="取消"
        okButtonProps={{ disabled: !archivePreview || archiveBusy }}
        confirmLoading={archiveBusy}
        onOk={() => void handleArchiveImport()}
        width={680}
      >
        <div style={{ display: 'grid', gap: 10 }}>
          <div style={{ fontSize: 12, color: 'var(--color-text-secondary)' }}>
            上传包含 Markdown 需求文档的 zip 归档。系统会经文档摄取生成 L0 切片与内容哈希，创建需求文档/版本；发布后同步为 Requirement 知识投影。
          </div>
          <input
            type="file"
            accept=".zip,application/zip"
            onChange={(e) => void handleArchiveFile(e.target.files?.[0] ?? null)}
          />
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={archivePublish}
              onChange={(e) => setArchivePublish(e.target.checked)}
            />
            导入后立即发布需求版本并同步知识投影
          </label>
          {archiveBusy && !archivePreview && <Spin size="small" />}
          {archivePreview && (
            <div style={{ display: 'grid', gap: 8 }}>
              <div style={{ fontSize: 12, color: 'var(--color-text-secondary)' }}>
                共 {archivePreview.summary.total} 个文档：新增 {archivePreview.summary.new}，更新{' '}
                {archivePreview.summary.updated}，未变化 {archivePreview.summary.unchanged}
              </div>
              <div style={{ maxHeight: 260, overflow: 'auto', border: '1px solid var(--color-border)', borderRadius: 6, padding: 8 }}>
                {archivePreview.documents.slice(0, 100).map((doc) => (
                  <div key={doc.relative_path} style={{ fontSize: 12, padding: '4px 0', borderBottom: '1px solid var(--color-divider)' }}>
                    <div style={{ fontWeight: 500 }}>{doc.title}</div>
                    <div style={{ color: 'var(--color-text-tertiary)' }}>
                      {doc.release_code} · 下一步 v{doc.next_version}
                      {doc.unchanged ? ' · 未变化将被跳过' : ''}
                    </div>
                  </div>
                ))}
                {archivePreview.documents.length > 100 && (
                  <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', paddingTop: 6 }}>
                    仅展示前 100 个文档，导入时会处理全部。
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </Modal>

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
