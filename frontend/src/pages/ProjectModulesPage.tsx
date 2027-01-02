import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Boxes, FileCode2, GitBranch, Plus, Search } from 'lucide-react';
import { getProjectKnowledge } from '@/api/knowledge';
import { getModuleCode, listCodeModules, submitNodeCreate, updateKnowledgeNode, type CodeModuleItem } from '@/api/cognition';
import type { KnowledgeEntry } from '@/types/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import Segmented from '@/components/ui/Segmented';
import StatusBadge from '@/components/ui/StatusBadge';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import FormField from '@/components/ui/FormField';
import { usePermission } from '@/hooks/usePermission';
import { buildModuleSource, moduleCodeRefsOf, type ModuleCodeRefDraft } from '@/utils/moduleCodeRefs';
import { extractErrorMessage } from '@/utils/errors';
import { stripMarkdown } from '@/utils/format';
import { freshnessConfig } from '@/constants/statusMappings';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';

type ViewMode = 'modules' | 'code' | 'deps';

interface ModuleFormState {
  name: string;
  responsibility: string;
  boundary: string;
  businessDomain: string;
  inputs: string;
  outputs: string;
  relatedRequirements: string;
  codeRefs: ModuleCodeRefDraft[];
}

const EMPTY_FORM: ModuleFormState = {
  name: '', responsibility: '', boundary: '', businessDomain: '', inputs: '', outputs: '', relatedRequirements: '', codeRefs: [],
};

function nodeIdOf(entry: KnowledgeEntry): string {
  return entry.knowledge_id ?? entry.id ?? '';
}

function DependencyRow({ projectId, entry }: { projectId: string; entry: KnowledgeEntry }) {
  const [open, setOpen] = useState(false);
  const [showAllEdges, setShowAllEdges] = useState(false);
  const id = nodeIdOf(entry);
  const props = entry.properties ?? {};
  const { data: code, isLoading, isError, refetch } = useQuery({
    queryKey: ['module-code', projectId, id],
    queryFn: () => getModuleCode(projectId, id),
    enabled: open,
    retry: false,
  });
  return (
    <div className="rr-panel" style={{ padding: '10px 12px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <strong style={{ flex: 1, fontSize: 'var(--text-sm)' }}>{String(props.module_name ?? entry.title ?? '模块')}</strong>
        <span className="rr-muted">代码模块 {code?.total ?? code?.items.length ?? '—'} · 依赖边 {code?.edges.length ?? '—'}</span>
        <Button variant="secondary" size="sm" onClick={() => setOpen((v) => !v)}>{open ? '收起' : '查看依赖'}</Button>
      </div>
      {open && (
        <div style={{ marginTop: 10 }}>
          {isLoading ? <Skeleton rows={2} /> : isError ? <ErrorState compact title="依赖数据加载失败" onRetry={() => void refetch()} /> : (code?.edges.length ?? 0) === 0 ? (
            <div className="rr-muted">该模块暂无已识别依赖边。</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {(showAllEdges ? code?.edges ?? [] : (code?.edges ?? []).slice(0, 20)).map((edge, idx) => (
                <div key={`${edge.from_id}-${edge.to_id}-${idx}`} style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', flexWrap: 'wrap' }}>
                  <code title={edge.from_path || edge.from_name || edge.from_id}>{edge.from_name || edge.from_id.slice(0, 8)}</code>
                  <span style={{ color: 'var(--rr-accent)' }}>→ {edge.dep_type} →</span>
                  <code title={edge.to_path || edge.to_name || edge.to_id}>{edge.to_name || edge.to_id.slice(0, 8)}</code>
                </div>
              ))}
              {(code?.edges.length ?? 0) > 20 && (
                <button type="button" className="knowledge-link-btn" style={{ alignSelf: 'flex-start' }} onClick={() => setShowAllEdges((v) => !v)}>
                  {showAllEdges ? '收起依赖边' : `查看全部 ${code?.edges.length ?? 0} 条依赖边`}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function ProjectModulesPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const [searchParams, setSearchParams] = useSearchParams();
  const rawView = searchParams.get('view');
  const view: ViewMode = rawView === 'code' || rawView === 'deps' ? rawView : 'modules';
  const setView = (next: ViewMode) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'modules') params.delete('view'); else params.set('view', next);
    setSearchParams(params, { replace: true });
    setCodePage(1);
  };
  const [keyword, setKeyword] = useState('');
  const [codeKeyword, setCodeKeyword] = useState('');
  const [codePage, setCodePage] = useState(1);
  const [domainFilter, setDomainFilter] = useState('');
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setCodeKeyword(keyword.trim());
      setCodePage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [keyword]);
  const [formOpen, setFormOpen] = useState(false);
  const [previewNodeId, setPreviewNodeId] = useState<string | null>(null);
  const [codeDetail, setCodeDetail] = useState<CodeModuleItem | null>(null);
  const [editing, setEditing] = useState<KnowledgeEntry | null>(null);
  const [form, setForm] = useState<ModuleFormState>(EMPTY_FORM);
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});

  const modulesQuery = useQuery({
    queryKey: ['project-modules', projectId],
    queryFn: () => getProjectKnowledge(projectId, { types: 'module_profile', limit: 200 }),
    enabled: !!projectId,
  });
  const codeQuery = useQuery({
    queryKey: ['code-modules', projectId, codePage, codeKeyword],
    queryFn: () => listCodeModules(projectId, {
      limit: 20,
      offset: (codePage - 1) * 20,
      q: codeKeyword || undefined,
    }),
    enabled: !!projectId && view === 'code',
  });

  const allModules = useMemo(() => modulesQuery.data?.items ?? [], [modulesQuery.data]);
  const businessModules = useMemo(() => allModules.filter((item) => item.properties?.module_kind !== 'code_directory'), [allModules]);
  const domains = useMemo(() => Array.from(new Set(businessModules.map((m) => String(m.properties?.business_domain ?? '').trim()).filter(Boolean))), [businessModules]);
  const filteredModules = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return businessModules.filter((entry) => {
      const props = entry.properties ?? {};
      if (domainFilter && String(props.business_domain ?? '') !== domainFilter) return false;
      if (kw && !`${String(props.module_name ?? entry.title ?? '')} ${entry.content ?? ''} ${moduleCodeRefsOf(entry).map((r) => r.file_path).join(' ')}`.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [businessModules, keyword, domainFilter]);

  const codeTotal = codeQuery.data?.total ?? 0;

  const saveMutation = useMutation({
    mutationFn: async () => {
      const props: Record<string, unknown> = {
        ...(editing?.properties ?? {}),
        module_name: form.name.trim(),
        responsibility: form.responsibility.trim(),
        module_kind: 'business',
        boundary: form.boundary.trim(),
        business_domain: form.businessDomain.trim(),
        inputs: form.inputs.split(/[\n,]/).map((s) => s.trim()).filter(Boolean),
        outputs: form.outputs.split(/[\n,]/).map((s) => s.trim()).filter(Boolean),
        related_requirements: form.relatedRequirements.split(',').map((s) => s.trim()).filter(Boolean),
      };
      const source = buildModuleSource(projectId, editing, form.codeRefs);
      if (editing) {
        return updateKnowledgeNode(projectId, nodeIdOf(editing), {
          base_version: Number(editing.version ?? 1),
          operation_id: `ui-module-update:${nodeIdOf(editing)}:${Date.now()}`,
          title: form.name.trim(),
          content: form.responsibility.trim(),
          properties: props,
          tags: ['module', 'business'],
          source,
        });
      }
      return submitNodeCreate(projectId, {
        entity_type: 'ModuleProfile',
        operation_id: `ui-module-create:${projectId}:${Date.now()}`,
        title: form.name.trim(),
        content: form.responsibility.trim(),
        properties: props,
        tags: ['module', 'business'],
        source,
      });
    },
    onSuccess: (res) => {
      message.success(`模块候选已提交（${res.status === 'pending_review' ? '待审批' : '已保存'}）`);
      setFormOpen(false);
      setEditing(null);
      void queryClient.invalidateQueries({ queryKey: ['project-modules', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '保存模块失败，请检查输入')),
  });

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormErrors({});
    setFormOpen(true);
  };
  const openEdit = (entry: KnowledgeEntry) => {
    const props = entry.properties ?? {};
    setEditing(entry);
    setForm({
      name: String(props.module_name ?? entry.title ?? ''),
      responsibility: String(props.responsibility ?? entry.content ?? ''),
      boundary: String(props.boundary ?? ''),
      businessDomain: String(props.business_domain ?? ''),
      inputs: Array.isArray(props.inputs) ? props.inputs.join(', ') : String(props.inputs ?? ''),
      outputs: Array.isArray(props.outputs) ? props.outputs.join(', ') : String(props.outputs ?? ''),
      relatedRequirements: Array.isArray(props.related_requirements) ? props.related_requirements.join(', ') : String(props.related_requirements ?? ''),
      codeRefs: moduleCodeRefsOf(entry),
    });
    setFormErrors({});
    setFormOpen(true);
  };
  const submitForm = () => {
    const errs: Record<string, string> = {};
    if (!form.name.trim()) errs.name = '请填写模块名称';
    if (!form.responsibility.trim()) errs.responsibility = '请填写模块职责';
    if (form.codeRefs.some((ref) => !ref.file_path.trim())) errs.codeRefs = '代码引用路径不能为空，请填写或删除空行';
    setFormErrors(errs);
    if (Object.keys(errs).length > 0) return;
    saveMutation.mutate();
  };

  const codeColumns: ColumnsType<CodeModuleItem> = [
    { title: '符号 / 类型', key: 'symbol', width: 210, render: (_: unknown, r) => <div><div style={{ fontWeight: 500 }}>{r.short_name || r.qualified_name}</div><div className="rr-muted">{r.module_type}</div></div> },
    { title: '路径', dataIndex: 'file_path', key: 'path', width: 280, render: (v: string) => <span className="mono" title={v}>{v.length > 46 ? `…${v.slice(-45)}` : v}</span> },
    { title: '限定名', dataIndex: 'qualified_name', key: 'qualified', width: 220, render: (v: string) => <span className="mono rr-truncate" title={v}>{v}</span> },
    { title: '行号', key: 'lines', width: 96, render: (_: unknown, r) => <span className="mono">{r.line_start}{r.line_end ? `-${r.line_end}` : ''}</span> },
  ];

  const loading = view === 'code' ? codeQuery.isLoading : modulesQuery.isLoading;
  const isError = view === 'code' ? codeQuery.isError : modulesQuery.isError;
  const retry = () => { if (view === 'code') void codeQuery.refetch(); else void modulesQuery.refetch(); };

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded ? (
        <PageHeader
          level={2}
          title="模块与代码"
          subtitle="按业务模块理解职责边界，并查看代码结构与依赖关系。"
          actions={
            <>
              <Segmented<ViewMode>
                ariaLabel="模块与代码视图"
                value={view}
                onChange={setView}
                options={[
                  { value: 'modules', label: '模块', icon: <Boxes size={13} /> },
                  { value: 'code', label: '代码结构', icon: <FileCode2 size={13} /> },
                  { value: 'deps', label: '依赖关系', icon: <GitBranch size={13} /> },
                ]}
              />
              {perm.canWrite && <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreate}>新建模块</Button>}
            </>
          }
        />
      ) : (
        <div className="rr-toolbar" style={{ marginBottom: 12 }}>
          {perm.canWrite && <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreate}>新建模块</Button>}
        </div>
      )}

      {view !== 'deps' && (
        <div className="rr-filter-bar">
          <div className="rr-toolbar">
            <div style={{ position: 'relative', flex: '1 1 240px', maxWidth: 380 }}>
              <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
              <input className="knowledge-input" style={{ width: '100%', paddingLeft: 32 }} value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder={view === 'modules' ? '搜索模块名称、职责或代码路径…' : '搜索符号名、路径或类型…'} aria-label="搜索模块或代码" />
            </div>
            {view === 'modules' && (
              <select className="knowledge-select" value={domainFilter} onChange={(e) => setDomainFilter(e.target.value)} aria-label="按业务领域筛选">
                <option value="">全部领域</option>
                {domains.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            )}
            <span className="rr-muted" style={{ marginLeft: 'auto' }}>{view === 'modules' ? `共 ${filteredModules.length} 个业务模块` : `共 ${codeTotal} 个代码模块`}</span>
            {(keyword || domainFilter) && <Button variant="secondary" size="sm" onClick={() => { setKeyword(''); setDomainFilter(''); setCodeKeyword(''); setCodePage(1); }}>清除筛选</Button>}
          </div>
        </div>
      )}

      {loading ? (
        <div className="rr-panel"><Skeleton variant={view === 'modules' ? 'cards' : 'table'} rows={view === 'modules' ? 3 : 8} /></div>
      ) : isError ? (
        <div className="rr-panel"><ErrorState title={view === 'code' ? '代码结构加载失败' : '模块列表加载失败'} description="暂时无法获取数据，请稍后重试。" onRetry={retry} /></div>
      ) : view === 'modules' ? (
        filteredModules.length === 0 ? (
          <div className="rr-panel">
            <EmptyState icon={<Boxes size={22} />} title={businessModules.length === 0 ? '暂无业务模块' : '没有匹配的业务模块'} description={businessModules.length === 0 ? (allModules.length > 0 ? '已归档的代码目录画像不计入业务模块；可新建业务模块，或前往数据源触发认知构建。' : '可新建模块，或前往数据源触发认知构建。') : '可清除筛选查看全部模块。'} actions={perm.canWrite && businessModules.length === 0 ? <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreate}>新建模块</Button> : undefined} />
          </div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(290px, 1fr))', gap: 12 }}>
            {filteredModules.map((entry) => {
              const props = entry.properties ?? {};
              const id = nodeIdOf(entry);
              const refs = moduleCodeRefsOf(entry);
              const related = Array.isArray(props.related_requirements) ? props.related_requirements : [];
              const fresh = freshnessConfig[entry.freshness];
              return (
                <article
                  key={id}
                  className="rr-panel rr-card--interactive"
                  role="button"
                  tabIndex={0}
                  style={{ display: 'flex', flexDirection: 'column', gap: 8, cursor: 'pointer' }}
                  onClick={() => setPreviewNodeId(id)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setPreviewNodeId(id); } }}
                >
                  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
                    <button
                      type="button"
                      onClick={(e) => { e.stopPropagation(); setPreviewNodeId(id); }}
                      style={{ border: 'none', background: 'transparent', padding: 0, textAlign: 'left', fontFamily: 'inherit', cursor: 'pointer', fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', lineHeight: 1.4 }}
                    >
                      {String(props.module_name ?? entry.title ?? '模块')}
                    </button>
                    <StatusBadge label={fresh?.label ?? entry.freshness} tone={fresh?.tone ?? 'neutral'} size="small" />
                  </div>
                  <div className="rr-muted">领域：{String(props.business_domain || '—')}</div>
                  <p className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>{stripMarkdown(entry.content) || '暂无职责说明'}</p>
                  <div className="rr-muted">代码路径 {refs.length} · 关联需求 {related.length}</div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 2, paddingTop: 8, borderTop: '1px solid var(--color-divider)' }}>
                    <Link to={`/projects/${projectId}/cognition/structure/modules/${id}`} onClick={(e) => e.stopPropagation()} style={{ fontSize: 'var(--text-sm)' }}>进入完整详情 →</Link>
                    {perm.canWrite && <Button variant="ghost" size="sm" onClick={(e) => { e.stopPropagation(); openEdit(entry); }}>编辑</Button>}
                  </div>
                </article>
              );
            })}
          </div>
        )
      ) : view === 'code' ? (
        <div className="rr-panel rr-panel--flush" style={{ minWidth: 0, maxWidth: '100%' }}>
          {codeTotal === 0 ? (
            <EmptyState icon={<FileCode2 size={22} />} title={keyword.trim() ? '没有匹配的代码模块' : '暂无代码模块'} description="代码索引完成后会展示类、函数、文件与行号信息。" />
          ) : (
            <div style={{ minWidth: 0, maxWidth: '100%' }}>
              <Table<CodeModuleItem>
                dataSource={codeQuery.data?.items ?? []}
                columns={codeColumns}
                rowKey="id"
                size="small"
                scroll={{ x: 820 }}
                onRow={(record) => ({
                  onClick: () => setCodeDetail(record),
                  onKeyDown: (e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setCodeDetail(record);
                    }
                  },
                  tabIndex: 0,
                  style: { cursor: 'pointer' },
                })}
                pagination={{ current: codePage, pageSize: 20, total: codeTotal, onChange: setCodePage, showSizeChanger: false, showTotal: (t) => `共 ${t} 个代码模块` }}
              />
            </div>
          )}
        </div>
      ) : (
        businessModules.length === 0 ? (
          <div className="rr-panel"><EmptyState icon={<GitBranch size={22} />} title="暂无业务模块依赖" description="创建业务模块并关联代码路径后，可在此按模块展开依赖关系。" /></div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div className="rr-muted">依赖关系默认折叠，展开时按模块加载代码模块与依赖边，避免首屏逐模块请求。</div>
            {businessModules.map((entry) => <DependencyRow key={nodeIdOf(entry)} projectId={projectId} entry={entry} />)}
          </div>
        )
      )}

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={previewNodeId}
        open={!!previewNodeId}
        onClose={() => setPreviewNodeId(null)}
        onSelectNode={(id) => setPreviewNodeId(id)}
      />

      <Modal
        open={!!codeDetail}
        title={codeDetail ? `${codeDetail.short_name || codeDetail.qualified_name} · 代码模块详情` : '代码模块详情'}
        footer={null}
        onCancel={() => setCodeDetail(null)}
        width={620}
      >
        {codeDetail && (
          <div className="rr-definition" style={{ gridTemplateColumns: 'max-content minmax(0, 1fr)', rowGap: 8 }}>
            <dt>符号名</dt><dd>{codeDetail.qualified_name}</dd>
            <dt>类型</dt><dd><StatusBadge label={codeDetail.module_type} tone="neutral" size="small" /></dd>
            <dt>文件路径</dt><dd className="mono" style={{ wordBreak: 'break-all' }}>{codeDetail.file_path}</dd>
            <dt>行号</dt><dd className="mono">{codeDetail.line_start}{codeDetail.line_end ? `-${codeDetail.line_end}` : ''}</dd>
            {codeDetail.signature && (<><dt>签名</dt><dd className="mono" style={{ wordBreak: 'break-all' }}>{codeDetail.signature}</dd></>)}
            <dt>操作</dt><dd>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(`${codeDetail.file_path}:${codeDetail.line_start}`);
                  message.success('路径与行号已复制');
                }}
              >
                复制路径与行号
              </Button>
            </dd>
          </div>
        )}
      </Modal>

      <Modal open={formOpen} title={editing ? '编辑业务模块' : '新建业务模块'} okText="提交候选" cancelText="取消" confirmLoading={saveMutation.isPending} onCancel={() => setFormOpen(false)} onOk={submitForm} width={680}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, maxHeight: '65vh', overflowY: 'auto', paddingRight: 4 }}>
          <FormField label="模块名称" required error={formErrors.name} htmlFor="module-name">
            <input id="module-name" className="knowledge-input" value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} />
          </FormField>
          <FormField label="职责" required error={formErrors.responsibility} htmlFor="module-responsibility">
            <textarea id="module-responsibility" className="knowledge-input" style={{ height: 76, padding: '8px 10px' }} value={form.responsibility} onChange={(e) => setForm((f) => ({ ...f, responsibility: e.target.value }))} />
          </FormField>
          <FormField label="边界" htmlFor="module-boundary">
            <textarea id="module-boundary" className="knowledge-input" style={{ height: 60, padding: '8px 10px' }} value={form.boundary} onChange={(e) => setForm((f) => ({ ...f, boundary: e.target.value }))} />
          </FormField>
          <FormField label="业务领域" htmlFor="module-domain">
            <input id="module-domain" className="knowledge-input" value={form.businessDomain} onChange={(e) => setForm((f) => ({ ...f, businessDomain: e.target.value }))} placeholder="如：医保、药库、收费" />
          </FormField>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <FormField label="输入" help="逗号分隔" htmlFor="module-inputs"><input id="module-inputs" className="knowledge-input" value={form.inputs} onChange={(e) => setForm((f) => ({ ...f, inputs: e.target.value }))} /></FormField>
            <FormField label="输出" help="逗号分隔" htmlFor="module-outputs"><input id="module-outputs" className="knowledge-input" value={form.outputs} onChange={(e) => setForm((f) => ({ ...f, outputs: e.target.value }))} /></FormField>
          </div>
          <FormField label="关联需求" help="填写需求 release_code 或 requirement_key，逗号分隔；用于显式关联需求节点。" htmlFor="module-requirements">
            <input id="module-requirements" className="knowledge-input" value={form.relatedRequirements} onChange={(e) => setForm((f) => ({ ...f, relatedRequirements: e.target.value }))} />
          </FormField>
          <div className="rr-field">
            <span className="rr-field-label">代码引用（code_refs）</span>
            <div className="rr-muted">用于将模块与代码目录/文件/符号显式关联，路径前缀会参与影响面匹配。</div>
            {form.codeRefs.map((ref, idx) => (
              <div key={idx} style={{ display: 'flex', gap: 6, marginTop: 6, alignItems: 'center' }}>
                <input aria-label={`代码引用路径 ${idx + 1}`} className="knowledge-input" style={{ flex: 1 }} placeholder="如 src/modules/insurance" value={ref.file_path} onChange={(e) => setForm((f) => ({ ...f, codeRefs: f.codeRefs.map((r, i) => (i === idx ? { ...r, file_path: e.target.value } : r)) }))} />
                <select aria-label={`符号类型 ${idx + 1}`} className="knowledge-select" value={ref.symbol_kind} onChange={(e) => setForm((f) => ({ ...f, codeRefs: f.codeRefs.map((r, i) => (i === idx ? { ...r, symbol_kind: e.target.value } : r)) }))}>
                  <option value="directory">目录</option><option value="file">文件</option><option value="module">模块</option><option value="class">类</option><option value="function">函数</option><option value="method">方法</option>
                </select>
                <Button variant="danger" size="sm" onClick={() => setForm((f) => ({ ...f, codeRefs: f.codeRefs.filter((_, i) => i !== idx) }))}>删除</Button>
              </div>
            ))}
            {formErrors.codeRefs && <div className="rr-field-error">{formErrors.codeRefs}</div>}
            <div style={{ marginTop: 6 }}>
              <Button variant="secondary" size="sm" icon={<Plus size={12} />} onClick={() => setForm((f) => ({ ...f, codeRefs: [...f.codeRefs, { file_path: '', symbol_kind: 'directory' }] }))}>添加代码引用</Button>
            </div>
          </div>
        </div>
      </Modal>
    </div>
  );
}
