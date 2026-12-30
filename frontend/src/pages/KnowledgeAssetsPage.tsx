import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Dropdown, Input, Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { AlertTriangle, BookOpen, ChevronLeft, ChevronRight, Copy, LayoutGrid, List, MoreHorizontal, Plus, RefreshCw, RotateCcw, Search, Trash2 } from 'lucide-react';
import { deprecateKnowledge, getAssetCodeSummary, getKnowledgeOverview, getProjectKnowledge, queryKnowledge } from '@/api/knowledge';
import { submitNodeCreate } from '@/api/cognition';
import type { FreshnessStatus, KnowledgeEntry, KnowledgeType } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime, formatTimeAgo, maskTechnicalIds, stripMarkdown } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import { usePermission } from '@/hooks/usePermission';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import Segmented from '@/components/ui/Segmented';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import FormField from '@/components/ui/FormField';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import IconButton from '@/components/ui/IconButton';
import { extractErrorMessage } from '@/utils/errors';

const PAGE_SIZE = 20;
const CREATE_TYPES: Array<{ value: string; label: string }> = [
  { value: 'Glossary', label: '术语' },
  { value: 'ModuleProfile', label: '业务模块' },
  { value: 'Constraint', label: '约束' },
  { value: 'Decision', label: '决策' },
  { value: 'DesignIntent', label: '设计意图' },
  { value: 'Pitfall', label: '踩坑' },
  { value: 'Risk', label: '风险' },
  { value: 'Solution', label: '方案' },
];

export default function KnowledgeAssetsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const [searchParams, setSearchParams] = useSearchParams();
  const view = searchParams.get('view') === 'table' ? 'table' : 'cards';
  const typeFilter = searchParams.get('type') ?? '';
  const freshFilter = searchParams.get('freshness') ?? '';
  const q = searchParams.get('q') ?? '';
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);
  const nodeId = searchParams.get('node');
  const [searchInput, setSearchInput] = useState(q);
  const [deprecateTarget, setDeprecateTarget] = useState<KnowledgeEntry | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [createBusy, setCreateBusy] = useState(false);
  const [createForm, setCreateForm] = useState({ entity_type: 'Glossary', title: '', content: '', propertiesJson: '{}', tags: '' });
  const [createErrors, setCreateErrors] = useState<Record<string, string>>({});

  useEffect(() => { setSearchInput(q); }, [q]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const trimmed = searchInput.trim();
      if (trimmed === q) return;
      const next = new URLSearchParams(searchParams);
      if (trimmed) next.set('q', trimmed); else next.delete('q');
      next.delete('page');
      setSearchParams(next, { replace: true });
    }, 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput]);

  const updateParams = (updates: Record<string, string | null>, keepNode = false) => {
    const next = new URLSearchParams(searchParams);
    Object.entries(updates).forEach(([key, value]) => {
      if (value == null || value === '') next.delete(key);
      else next.set(key, value);
    });
    if (!keepNode && !('node' in updates)) next.delete('node');
    setSearchParams(next, { replace: true });
  };

  const listQuery = useQuery({
    queryKey: ['knowledge-assets', projectId, typeFilter, freshFilter, page],
    queryFn: () => getProjectKnowledge(projectId, {
      types: typeFilter || undefined,
      freshness: freshFilter || undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    }),
    enabled: !!projectId && !q,
    placeholderData: keepPreviousData,
  });
  const searchQuery = useQuery({
    queryKey: ['knowledge-assets-search', projectId, q, typeFilter, freshFilter],
    queryFn: () => queryKnowledge({
      project_id: projectId,
      query: q,
      knowledge_types: typeFilter ? [typeFilter] : undefined,
      freshness: freshFilter || undefined,
      top_k: 50,
    }),
    enabled: !!projectId && !!q,
    placeholderData: keepPreviousData,
  });
  const overviewQuery = useQuery({ queryKey: ['knowledge-overview', projectId], queryFn: () => getKnowledgeOverview(projectId), enabled: !!projectId, staleTime: 15_000, retry: false });

  const searchActive = !!q;
  const rawItems = useMemo(
    () => (searchActive ? (searchQuery.data?.items ?? []) : (listQuery.data?.items ?? [])),
    [searchActive, searchQuery.data, listQuery.data],
  );
  const totalCount = searchActive ? rawItems.length : (listQuery.data?.total ?? rawItems.length);
  const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const displayItems = searchActive ? rawItems.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE) : rawItems;
  const codeAssetIds = useMemo(
    () => displayItems
      .filter((entry) => entry.knowledge_type === 'CodeSnippet')
      .map((entry) => entry.knowledge_id ?? entry.id ?? '')
      .filter(Boolean),
    [displayItems],
  );
  const assetSummaryQuery = useQuery({
    queryKey: ['asset-code-summary', projectId, codeAssetIds.join(',')],
    queryFn: () => getAssetCodeSummary(projectId, codeAssetIds),
    enabled: !!projectId && codeAssetIds.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 15_000,
    retry: false,
  });

  const stats = useMemo(() => {
    const summary = listQuery.data?.freshness_summary ?? {};
    const overview = overviewQuery.data;
    const countBy = (key: FreshnessStatus) => typeof summary[key] === 'number' ? summary[key] : rawItems.filter((e) => e.freshness === key).length;
    return {
      total: overview?.nodes.total ?? listQuery.data?.total ?? rawItems.length,
      pending: overview?.pending.batches ?? 0,
      stale: countBy('stale'),
      conflicted: countBy('conflicted'),
    };
  }, [listQuery.data, overviewQuery.data, rawItems]);

  const deprecateMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) => deprecateKnowledge(projectId, entry.knowledge_id ?? entry.id ?? '', entry.knowledge_type, '知识资产页手动废弃'),
    onSuccess: () => {
      message.success('知识已废弃并归档');
      setDeprecateTarget(null);
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets-search', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '废弃失败，请稍后重试')),
  });

  const handleCreate = async () => {
    const errs: Record<string, string> = {};
    if (!createForm.title.trim()) errs.title = '请填写标题';
    let properties: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(createForm.propertiesJson || '{}');
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('must be object');
      properties = parsed as Record<string, unknown>;
    } catch {
      errs.properties = '属性必须是合法的 JSON 对象，例如 {"module_name":"医保限价"}';
    }
    setCreateErrors(errs);
    if (Object.keys(errs).length) return;
    setCreateBusy(true);
    try {
      await submitNodeCreate(projectId, {
        entity_type: createForm.entity_type,
        title: createForm.title.trim(),
        content: createForm.content.trim(),
        properties,
        tags: createForm.tags.split(',').map((t) => t.trim()).filter(Boolean),
      });
      message.success('知识候选已提交，等待审批或已按规则生效');
      setCreateOpen(false);
      setCreateForm({ entity_type: 'Glossary', title: '', content: '', propertiesJson: '{}', tags: '' });
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
    } catch (err) {
      message.error(extractErrorMessage(err, '创建知识失败'));
    } finally {
      setCreateBusy(false);
    }
  };

  const openNode = (entry: KnowledgeEntry) => {
    const next = new URLSearchParams(searchParams);
    next.set('node', entry.knowledge_id ?? entry.id ?? '');
    setSearchParams(next, { replace: true });
  };
  const closeNode = () => {
    const next = new URLSearchParams(searchParams);
    next.delete('node');
    setSearchParams(next, { replace: true });
  };
  const hasFilter = Boolean(q || typeFilter || freshFilter);

  const columns: ColumnsType<KnowledgeEntry> = [
    {
      title: '主题',
      dataIndex: 'topic',
      key: 'topic',
      width: 300,
      render: (topic: string, record) => (
        <button type="button" onClick={() => openNode(record)} style={{ display: 'block', width: '100%', textAlign: 'left', background: 'transparent', border: 'none', padding: 0, cursor: 'pointer', fontFamily: 'inherit' }}>
          <span className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500, lineHeight: 1.45 }}>{stripMarkdown(record.title || topic)}</span>
          <span className="rr-clamp-2" style={{ display: 'block', marginTop: 3, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', lineHeight: 1.45 }}>{maskTechnicalIds(stripMarkdown(record.content_preview || record.content))}</span>
        </button>
      ),
    },
    { title: '类型', dataIndex: 'knowledge_type', key: 'type', width: 90, render: (type: KnowledgeType) => { const cfg = knowledgeTypeConfig[type]; return <StatusBadge label={cfg?.label ?? type} tone={cfg?.tone ?? 'neutral'} size="small" />; } },
    { title: '状态', dataIndex: 'freshness', key: 'freshness', width: 84, render: (freshness: FreshnessStatus) => { const cfg = freshnessConfig[freshness]; return <StatusBadge label={cfg?.label ?? freshness} tone={cfg?.tone ?? 'neutral'} size="small" />; } },
    { title: '置信度', dataIndex: 'confidence', key: 'confidence', width: 76, render: (v: number) => <span className="mono">{formatConfidence(v ?? 0)}</span> },
    { title: '向量', key: 'vector', width: 80, render: (_: unknown, r) => <StatusBadge label={r.vector_ready ? '就绪' : '未生成'} tone={r.vector_ready ? 'success' : 'neutral'} size="small" /> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 64, render: (v?: number) => <span className="mono">{v != null ? `v${v}` : '—'}</span> },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated', width: 136, render: (v: string) => <span className="rr-muted" title={formatDateTime(v)}>{formatDateTime(v)}</span> },
    {
      title: '操作',
      key: 'action',
      width: 116,
      fixed: 'right',
      render: (_: unknown, record) => {
        const items = [
          { key: 'copy', icon: <Copy size={13} />, label: '复制链接', onClick: () => { const url = `${window.location.origin}${import.meta.env.BASE_URL}projects/${projectId}/cognition/knowledge?node=${record.knowledge_id}`; void navigator.clipboard?.writeText(url); message.success('节点链接已复制'); } },
          ...(perm.canManage ? [{ key: 'deprecate', danger: true, icon: <Trash2 size={13} />, label: '废弃', disabled: record.freshness === 'deprecated' || deprecateMutation.isPending, onClick: () => setDeprecateTarget(record) }] : []),
        ];
        return (
          <div className="rr-inline-actions">
            <Button variant="ghost" size="sm" onClick={() => openNode(record)}>查看</Button>
            <Dropdown menu={{ items }} trigger={['click']} placement="bottomRight">
              <span><IconButton label="更多操作" size={28}><MoreHorizontal size={14} /></IconButton></span>
            </Dropdown>
          </div>
        );
      },
    },
  ];

  const loading = searchActive ? (searchQuery.isLoading && !searchQuery.data) : (listQuery.isLoading && !listQuery.data);
  const isError = searchActive ? searchQuery.isError && !searchQuery.data : listQuery.isError && !listQuery.data;
  const retry = () => { if (searchActive) void searchQuery.refetch(); else void listQuery.refetch(); };

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && (
        <PageHeader
          level={2}
          title="知识资产"
          subtitle="经审批沉淀的知识资产与治理入口。"
          actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { invalidateProjectKnowledge(queryClient, projectId); void listQuery.refetch(); void overviewQuery.refetch(); }}>刷新</Button>}
        />
      )}

      <div className="rr-metric-grid">
        <Link to={`/projects/${projectId}/cognition/knowledge`} className="rr-metric-card" style={{ textDecoration: 'none' }}><div className="rr-metric-label">知识总数</div><div className="rr-metric-value">{stats.total}</div><div className="rr-metric-hint">项目内已生效与历史知识</div></Link>
        <Link to={`/projects/${projectId}/cognition/knowledge?section=pending`} className="rr-metric-card" style={{ textDecoration: 'none' }}><div className="rr-metric-label">待审批</div><div className="rr-metric-value" style={{ color: stats.pending > 0 ? 'var(--state-warning)' : undefined }}>{stats.pending}</div><div className="rr-metric-hint">待人工审核的候选批次</div></Link>
        <button type="button" className="rr-metric-card" style={{ fontFamily: 'inherit' }} onClick={() => updateParams({ freshness: freshFilter === 'stale' ? null : 'stale', page: null })}><div className="rr-metric-label">过期知识</div><div className="rr-metric-value" style={{ color: stats.stale > 0 ? 'var(--state-warning)' : undefined }}>{stats.stale}</div><div className="rr-metric-hint">点击筛选过期知识</div></button>
        <button type="button" className="rr-metric-card" style={{ fontFamily: 'inherit' }} onClick={() => updateParams({ freshness: freshFilter === 'conflicted' ? null : 'conflicted', page: null })}><div className="rr-metric-label">质量告警</div><div className="rr-metric-value" style={{ color: stats.conflicted > 0 ? 'var(--state-warning)' : undefined }}>{stats.conflicted}</div><div className="rr-metric-hint">冲突或需治理的知识</div></button>
      </div>

      <div className="rr-filter-bar">
        <div className="rr-toolbar rr-toolbar--between">
          <div className="rr-toolbar">
            <div style={{ position: 'relative', flex: '1 1 240px', minWidth: 220, maxWidth: 400 }}>
              <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
              <input type="search" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} placeholder="搜索知识标题或内容（混合检索）…" className="knowledge-input" style={{ width: '100%', paddingLeft: 32 }} aria-label="搜索知识资产" />
            </div>
            <select className="knowledge-select" aria-label="知识类型" value={typeFilter} onChange={(e) => updateParams({ type: e.target.value, page: null })}>
              <option value="">全部类型</option>
              {(Object.entries(knowledgeTypeConfig) as [KnowledgeType, { label: string }][]).map(([key, cfg]) => <option key={key} value={key}>{cfg.label}</option>)}
            </select>
            <select className="knowledge-select" aria-label="新鲜度" value={freshFilter} onChange={(e) => updateParams({ freshness: e.target.value, page: null })}>
              <option value="">全部状态</option>
              {(Object.entries(freshnessConfig) as [FreshnessStatus, { label: string }][]).map(([key, cfg]) => <option key={key} value={key}>{cfg.label}</option>)}
            </select>
            {hasFilter && <Button variant="secondary" size="sm" icon={<RotateCcw size={12} />} onClick={() => { setSearchInput(''); const next = new URLSearchParams(); if (view === 'table') next.set('view', 'table'); if (nodeId) next.set('node', nodeId); setSearchParams(next, { replace: true }); }}>清除筛选</Button>}
          </div>
          <div className="rr-toolbar">
            <Segmented
              ariaLabel="知识资产视图"
              value={view}
              onChange={(next) => updateParams({ view: next === 'cards' ? null : next, page: null }, true)}
              options={[{ value: 'cards', label: '卡片', icon: <LayoutGrid size={13} /> }, { value: 'table', label: '表格', icon: <List size={13} /> }]}
            />
            {perm.canWrite && <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => { setCreateErrors({}); setCreateOpen(true); }}>新增知识</Button>}
          </div>
        </div>
        <div className="rr-toolbar rr-toolbar--between" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          <span>{searchActive ? `找到 ${rawItems.length} 条相关结果${rawItems.length >= 50 ? '（最多展示 50 条）' : ''}` : totalCount > 0 ? `第 ${(safePage - 1) * PAGE_SIZE + 1}–${Math.min(safePage * PAGE_SIZE, totalCount)} 条 / 共 ${totalCount} 条` : '共 0 条'}</span>
          <span>卡片与表格统一每页 {PAGE_SIZE} 条 · 点击条目查看详情与来源</span>
        </div>
      </div>

      {searchActive && searchQuery.data?.degraded && (
        <div className="rr-banner warning" role="status"><AlertTriangle size={15} /><span>混合检索已降级{searchQuery.data.degraded_reason ? `：${searchQuery.data.degraded_reason}` : '，当前仅使用可用引擎结果'}。</span></div>
      )}

      {loading ? (
        <div className="rr-panel"><Skeleton variant={view === 'cards' ? 'cards' : 'table'} rows={view === 'cards' ? 6 : 8} /></div>
      ) : isError ? (
        <div className="rr-panel"><ErrorState title="知识资产加载失败" description="暂时无法获取知识列表，请稍后重试。" onRetry={retry} /></div>
      ) : displayItems.length === 0 ? (
        <div className="rr-panel">
          <EmptyState
            icon={<BookOpen size={22} />}
            title={hasFilter ? '没有符合筛选条件的知识资产' : '暂无知识资产'}
            description={hasFilter ? '可清除筛选查看全部知识。' : '可通过新增知识提交候选，或前往需求模块导入需求归档。'}
            actions={hasFilter ? <Button variant="secondary" onClick={() => { setSearchInput(''); const next = new URLSearchParams(); if (view === 'table') next.set('view', 'table'); setSearchParams(next, { replace: true }); }}>清除筛选</Button> : (
              <>
                {perm.canWrite && <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => setCreateOpen(true)}>新增知识</Button>}
                <Link to={`/requirements?projectId=${projectId}`}><Button variant="secondary" size="sm">前往需求模块导入需求归档</Button></Link>
              </>
            )}
          />
        </div>
      ) : view === 'cards' ? (
        <div className="knowledge-entry-grid">
          {displayItems.map((entry) => {
            const typeCfg = knowledgeTypeConfig[entry.knowledge_type];
            const fresh = freshnessConfig[entry.freshness];
            const codeSummary = assetSummaryQuery.data?.items?.[entry.knowledge_id ?? entry.id ?? ''];
            const codeModule = codeSummary?.code_module ?? null;
            return (
              <article key={entry.knowledge_id} className="rr-card rr-card--interactive" style={{ display: 'flex', flexDirection: 'column', gap: 8, cursor: 'pointer' }} onClick={() => openNode(entry)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openNode(entry); } }} role="button" tabIndex={0}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <StatusBadge label={typeCfg?.label ?? entry.knowledge_type} tone={typeCfg?.tone ?? 'neutral'} size="small" />
                  <StatusBadge label={fresh?.label ?? entry.freshness} tone={fresh?.tone ?? 'neutral'} size="small" />
                  {entry.vector_ready && <StatusBadge label="向量就绪" tone="success" size="small" />}
                </div>
                <div className="rr-clamp-2" style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', lineHeight: 1.45 }}>{stripMarkdown(entry.title || entry.topic)}</div>
                <div className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>{maskTechnicalIds(stripMarkdown(entry.content_preview || entry.content))}</div>
                <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                  {(entry.tags ?? []).slice(0, 2).map((tag) => <span key={tag} className="rr-status-badge tone-neutral">#{tag}</span>)}
                </div>
                {codeSummary && (codeSummary.code_ref || codeSummary.requirements.length > 0 || codeSummary.recent_commits.length > 0) && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
                    {codeModule?.file_path && (
                      <span className="mono" style={{ color: 'var(--color-text-tertiary)' }}>
                        {codeModule.file_path}{codeModule.line_start ? `:${codeModule.line_start}${codeModule.line_end ? `-${codeModule.line_end}` : ''}` : ''}
                      </span>
                    )}
                    {codeSummary.stale && <StatusBadge label="代码待复核" tone="warning" size="small" />}
                    {codeSummary.requirements.slice(0, 2).map((req) => (
                      <span key={`${req.node_id || req.requirement_key || ''}-${req.status}`}>
                        需求：{req.requirement_key || req.title || req.node_id || '未命名'}
                        {req.status !== 'confirmed' ? '（候选）' : ''}
                      </span>
                    ))}
                    {codeSummary.recent_commits[0] && (
                      <span className="rr-clamp-1">
                        提交 {codeSummary.recent_commits[0].commit_hash.slice(0, 7)} {codeSummary.recent_commits[0].summary || ''}
                      </span>
                    )}
                  </div>
                )}
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 'auto', paddingTop: 8, borderTop: '1px solid var(--color-divider)', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                  <span>置信度 {formatConfidence(entry.confidence_score ?? entry.confidence)}</span>
                  <span title={formatDateTime(entry.updated_at ?? entry.created_at)}>{formatTimeAgo(entry.updated_at ?? entry.created_at)}</span>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="rr-panel rr-panel--flush">
          <Table<KnowledgeEntry> dataSource={displayItems} columns={columns} rowKey="knowledge_id" size="small" scroll={{ x: 1040 }} pagination={{ pageSize: PAGE_SIZE, current: safePage, total: totalCount, showSizeChanger: false, onChange: (p) => updateParams({ page: p > 1 ? String(p) : null }, true), showTotal: (t) => `共 ${t} 条` }} />
        </div>
      )}

      {totalPages > 1 && view === 'cards' && (
        <div className="knowledge-pagination">
          <button type="button" className="knowledge-page-btn" disabled={safePage <= 1} onClick={() => updateParams({ page: safePage - 1 <= 1 ? null : String(safePage - 1) }, true)}><ChevronLeft size={14} /> 上一页</button>
          <span className="knowledge-page-info">第 {safePage} / {totalPages} 页</span>
          <button type="button" className="knowledge-page-btn" disabled={safePage >= totalPages} onClick={() => updateParams({ page: String(safePage + 1) }, true)}>下一页 <ChevronRight size={14} /></button>
        </div>
      )}

      <Modal open={createOpen} title="新增知识候选" okText="提交候选" cancelText="取消" confirmLoading={createBusy} onCancel={() => setCreateOpen(false)} onOk={() => void handleCreate()} width={640}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <FormField label="知识类型" required htmlFor="asset-create-type">
            <select id="asset-create-type" className="knowledge-select" style={{ width: '100%' }} value={createForm.entity_type} onChange={(e) => setCreateForm((f) => ({ ...f, entity_type: e.target.value }))}>
              {CREATE_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
            </select>
          </FormField>
          <FormField label="标题" required error={createErrors.title} htmlFor="asset-create-title"><Input id="asset-create-title" value={createForm.title} onChange={(e) => setCreateForm((f) => ({ ...f, title: e.target.value }))} aria-invalid={!!createErrors.title} /></FormField>
          <FormField label="正文内容" htmlFor="asset-create-content"><Input.TextArea id="asset-create-content" rows={4} value={createForm.content} onChange={(e) => setCreateForm((f) => ({ ...f, content: e.target.value }))} /></FormField>
          <FormField label="类型属性（JSON）" error={createErrors.properties} help='如业务模块需要 {"module_name":"医保限价","responsibility":"..."}' htmlFor="asset-create-props"><Input.TextArea id="asset-create-props" rows={3} className="mono" value={createForm.propertiesJson} onChange={(e) => setCreateForm((f) => ({ ...f, propertiesJson: e.target.value }))} /></FormField>
          <FormField label="标签" help="逗号分隔，最多 2 个标签会在卡片上展示" htmlFor="asset-create-tags"><Input id="asset-create-tags" value={createForm.tags} onChange={(e) => setCreateForm((f) => ({ ...f, tags: e.target.value }))} /></FormField>
          <div className="rr-muted">提交后进入现有审批流；分析或重要候选需要人工审批后生效。</div>
        </div>
      </Modal>

      <ConfirmDialog
        open={!!deprecateTarget}
        title={`废弃知识「${deprecateTarget?.title || deprecateTarget?.topic || ''}」？`}
        description="废弃后该知识将归档并保留审计记录，不再作为活跃知识展示。"
        impact="此操作不可在界面撤销，如需继续使用可恢复历史版本或重新提交候选。"
        confirmText="确认废弃"
        danger
        loading={deprecateMutation.isPending}
        onCancel={() => setDeprecateTarget(null)}
        onConfirm={() => { if (deprecateTarget) deprecateMutation.mutate(deprecateTarget); }}
      />

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={nodeId}
        open={!!nodeId}
        onClose={closeNode}
        onSelectNode={(id) => { const next = new URLSearchParams(searchParams); next.set('node', id); setSearchParams(next, { replace: true }); }}
      />
    </div>
  );
}
