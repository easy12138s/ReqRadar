import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, Select, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { FileArchive, FileText, Play, Plus, Save, Upload } from 'lucide-react';
import {
  createRequirementTextDraft,
  getProjectRequirement,
  importRequirementArchive,
  listProjectRequirements,
  listProjects,
  parseRequirementDocument,
  previewRequirementArchive,
  publishRequirement,
  type RequirementArchivePreview,
  type RequirementDocumentDetail,
  type RequirementDocumentSummary,
} from '@/api/projects';
import { getPortfolio } from '@/api/cognition';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

const PRIORITIES = ['P0', 'P1', 'P2', 'P3'];
const SYNC_STATUS: Record<string, { label: string; tone: 'success' | 'info' | 'error' | 'neutral' }> = {
  syncing: { label: '同步中', tone: 'info' },
  synced: { label: '已同步', tone: 'success' },
  failed: { label: '同步失败', tone: 'error' },
  unknown: { label: '未知', tone: 'neutral' },
};

function syncBadge(status?: string) {
  return SYNC_STATUS[status || 'unknown'] ?? SYNC_STATUS.unknown;
}

export default function RequirementsPage() {
  const navigate = useNavigate();
  const { projectId: routeProjectId, documentId: routeDocumentId } = useParams<{
    projectId?: string;
    documentId?: string;
  }>();
  const [searchParams] = useSearchParams();
  const projectId = routeProjectId || searchParams.get('projectId') || '';
  const selectedDocId = routeDocumentId ? Number(routeDocumentId) : null;
  const queryClient = useQueryClient();
  const perm = usePermission(projectId || undefined);

  const [newOpen, setNewOpen] = useState(false);
  const [newTitle, setNewTitle] = useState('');
  const [newContent, setNewContent] = useState('');
  const [newFile, setNewFile] = useState<File | null>(null);
  const [newError, setNewError] = useState('');
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [priority, setPriority] = useState('P2');
  const [moduleName, setModuleName] = useState('');
  const [acceptanceCriteria, setAcceptanceCriteria] = useState('');
  const [detailError, setDetailError] = useState('');
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const detailUploadRef = useRef<HTMLInputElement>(null);
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const [archivePreview, setArchivePreview] = useState<RequirementArchivePreview | null>(null);
  const [archivePublish, setArchivePublish] = useState(true);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [archiveError, setArchiveError] = useState('');

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);
  const portfolioQuery = useQuery({
    queryKey: ['projects-portfolio', 'requirements'],
    queryFn: () => getPortfolio({ limit: 200, offset: 0 }),
    enabled: !projectId,
    retry: false,
  });
  const requirementsQuery = useQuery({
    queryKey: ['project-requirements', projectId],
    queryFn: () => listProjectRequirements(projectId),
    enabled: !!projectId,
    retry: false,
  });
  const detailQuery = useQuery({
    queryKey: ['project-requirement', projectId, selectedDocId],
    queryFn: () => getProjectRequirement(projectId, selectedDocId!),
    enabled: !!projectId && selectedDocId != null,
    retry: false,
  });
  const detail = detailQuery.data as RequirementDocumentDetail | undefined;

  useEffect(() => {
    if (!detail) return;
    const latest = detail.latest_release;
    setTitle(detail.title || '');
    setContent(detail.content || '');
    setPriority(String(latest?.context_json?.priority || 'P2'));
    setModuleName(String(latest?.context_json?.module || ''));
    setAcceptanceCriteria(String(latest?.context_json?.acceptance_criteria || ''));
    setDetailError('');
  }, [detail]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['project-requirements', projectId] });
    if (selectedDocId != null) {
      void queryClient.invalidateQueries({ queryKey: ['project-requirement', projectId, selectedDocId] });
    }
  };

  const createDraftMutation = useMutation({
    mutationFn: async () => {
      if (newFile) {
        const parsed = await parseRequirementDocument(projectId, newFile, {
          role: 'requirement',
          title: newTitle.trim() || undefined,
        });
        return parsed.requirement_document_id;
      }
      if (!newTitle.trim()) throw new Error('请填写需求标题');
      if (newContent.trim().length < 10) throw new Error('需求正文至少需要 10 个字符');
      const draft = await createRequirementTextDraft(projectId, {
        title: newTitle.trim(),
        content: newContent.trim(),
      });
      return draft.requirement_document_id;
    },
    onSuccess: (docId) => {
      message.success('需求草稿已保存');
      setNewOpen(false);
      setNewTitle('');
      setNewContent('');
      setNewFile(null);
      setNewError('');
      invalidate();
      if (docId) navigate(`/requirements/${projectId}/${docId}`);
    },
    onError: (err) => setNewError(extractErrorMessage(err, '保存需求草稿失败')),
  });

  const saveDraftMutation = useMutation({
    mutationFn: async () => {
      if (!selectedDocId) throw new Error('缺少需求文档');
      if (!title.trim()) throw new Error('请填写需求标题');
      if (content.trim().length < 10) throw new Error('需求正文至少需要 10 个字符');
      return createRequirementTextDraft(projectId, {
        title: title.trim(),
        content: content.trim(),
        requirement_document_id: selectedDocId,
      });
    },
    onSuccess: () => {
      message.success('草稿已保存');
      invalidate();
    },
    onError: (err) => setDetailError(extractErrorMessage(err, '保存草稿失败')),
  });

  const uploadDraftMutation = useMutation({
    mutationFn: (file: File) => {
      if (!selectedDocId) throw new Error('缺少需求文档');
      return parseRequirementDocument(projectId, file, {
        role: 'requirement',
        requirementDocumentId: selectedDocId,
        title: title.trim() || undefined,
      });
    },
    onSuccess: (parsed) => {
      if (parsed.title) setTitle(parsed.title);
      if (parsed.markdown_text) setContent(parsed.markdown_text);
      message.success('需求文档已解析并更新草稿');
      invalidate();
    },
    onError: (err) => setDetailError(extractErrorMessage(err, '上传需求文档失败')),
  });

  const publishMutation = useMutation({
    mutationFn: async () => {
      if (!selectedDocId) throw new Error('缺少需求文档');
      if (!title.trim()) throw new Error('请填写需求标题');
      if (content.trim().length < 10) throw new Error('需求正文至少需要 10 个字符');
      return publishRequirement(projectId, {
        requirement_document_id: selectedDocId,
        base_release_id: detail?.latest_release?.id ?? null,
        title: title.trim(),
        content: content.trim(),
        priority,
        module: moduleName.trim() || undefined,
        acceptance_criteria: acceptanceCriteria.trim() || undefined,
      });
    },
    onSuccess: (res) => {
      message.success(`需求已发布：${res.release_code} v${res.version}`);
      invalidate();
    },
    onError: (err) => message.error(extractErrorMessage(err, '发布需求失败，请稍后重试')),
  });

  const handleArchiveFile = async (file: File | null) => {
    setArchiveError('');
    setArchiveFile(file);
    setArchivePreview(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.zip')) {
      setArchiveError('仅支持 .zip 需求归档文件');
      setArchiveFile(null);
      return;
    }
    setArchiveBusy(true);
    try {
      setArchivePreview(await previewRequirementArchive(projectId, file));
    } catch (err) {
      setArchiveError(extractErrorMessage(err, '需求归档解析失败'));
      setArchiveFile(null);
    } finally {
      setArchiveBusy(false);
    }
  };

  const handleArchiveImport = async () => {
    if (!archiveFile || !projectId) return;
    setArchiveBusy(true);
    setArchiveError('');
    try {
      const result = await importRequirementArchive(projectId, archiveFile, archivePublish);
      message.success(`需求归档导入完成：新增/更新 ${result.summary.created}，未变化 ${result.summary.unchanged}${archivePublish ? `，已发布 ${result.summary.published}` : ''}`);
      setArchiveFile(null);
      setArchivePreview(null);
      invalidate();
    } catch (err) {
      setArchiveError(extractErrorMessage(err, '需求归档导入失败'));
    } finally {
      setArchiveBusy(false);
    }
  };

  const projectSelect = (
    <Select
      showSearch
      optionFilterProp="label"
      placeholder="请选择项目"
      value={projectId || undefined}
      style={{ minWidth: 240 }}
      options={projects.map((p) => ({ value: p.id, label: p.name }))}
      onChange={(value: string) => navigate(`/requirements?projectId=${value}`)}
      notFoundContent={projectsQuery.isLoading ? '加载中…' : '暂无项目'}
      aria-label="选择项目"
    />
  );

  if (!projectId) {
    const portfolioItems = portfolioQuery.data?.items ?? [];
    const totalRequirementNodes = portfolioItems.reduce((sum, item) => sum + Number(item.requirement_count ?? 0), 0);
    const projectsWithRequirements = portfolioItems.filter((item) => Number(item.requirement_count ?? 0) > 0).length;
    const totalProjects = portfolioQuery.data?.total ?? portfolioItems.length;
    const totalReleases = Object.values(projectsQuery.data?.stats ?? {}).reduce(
      (sum, stats) => sum + Number(stats.release_count ?? 0),
      0,
    );
    const statsLoading = portfolioQuery.isLoading || projectsQuery.isLoading;
    return (
      <div className="rr-page rr-page--workspace">
        <div className="rr-panel" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', padding: '12px 16px' }}>
          <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
            全部项目需求节点 <strong>{statsLoading ? '—' : totalRequirementNodes}</strong>
            <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
            已发布版本 <strong>{statsLoading ? '—' : totalReleases}</strong>
            <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
            覆盖项目 <strong>{statsLoading ? '—' : `${projectsWithRequirements}/${totalProjects}`}</strong>
          </span>
          <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {projectSelect}
          </span>
        </div>
        <div className="rr-panel">
          <EmptyState
            icon={<FileText size={22} />}
            title="请选择项目查看需求"
            description="未选择项目时展示所有项目的需求节点统计；可在上方筛选项目，查看和管理需求草稿与发布版本。"
          />
        </div>
      </div>
    );
  }

  if (selectedDocId != null) {
    const canWrite = perm.canWrite;
    const releases = detail?.releases ?? [];
    return (
      <div className="rr-page rr-page--workspace">
        <PageHeader
          title={detail?.title || '需求详情'}
          subtitle="编辑需求草稿、上传新文档或独立发布需求版本；发布后异步同步 Requirement 节点。"
          back
          backTo={`/requirements?projectId=${projectId}`}
          backLabel="返回需求列表"
          actions={
            <>
              <Button variant="secondary" icon={<Play size={14} />} onClick={() => navigate(`/analysis/new?projectId=${projectId}&requirementDocumentId=${selectedDocId}`)}>发起分析</Button>
              {projectSelect}
            </>
          }
        />
        {detailError && <div className="rr-banner error" role="alert" style={{ marginBottom: 12 }}>{detailError}</div>}
        {detailQuery.isLoading ? (
          <div className="rr-panel"><Skeleton rows={6} /></div>
        ) : detailQuery.isError || !detail ? (
          <div className="rr-panel"><ErrorState title="需求加载失败" description="暂时无法读取需求详情，请稍后重试。" onRetry={() => void detailQuery.refetch()} /></div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 300px', gap: 16, alignItems: 'start' }}>
            <div className="rr-panel rr-panel--lg" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <FormField label="需求标题" required htmlFor="req-title">
                <input id="req-title" className="knowledge-input" value={title} disabled={!canWrite} onChange={(e) => setTitle(e.target.value)} />
              </FormField>
              <FormField label="需求正文" required help={`至少 10 字；当前 ${content.trim().length} 字`} htmlFor="req-content">
                <textarea id="req-content" className="knowledge-input" style={{ minHeight: 260, padding: '10px 12px', resize: 'vertical', lineHeight: 1.6 }} value={content} disabled={!canWrite} onChange={(e) => setContent(e.target.value)} />
              </FormField>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10 }}>
                <FormField label="优先级" htmlFor="req-priority">
                  <select id="req-priority" className="knowledge-select" value={priority} disabled={!canWrite} onChange={(e) => setPriority(e.target.value)}>
                    {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                </FormField>
                <FormField label="业务模块" htmlFor="req-module">
                  <input id="req-module" className="knowledge-input" value={moduleName} disabled={!canWrite} onChange={(e) => setModuleName(e.target.value)} placeholder="如：医保服务" />
                </FormField>
              </div>
              <FormField label="验收标准（可选）" htmlFor="req-acceptance">
                <input id="req-acceptance" className="knowledge-input" value={acceptanceCriteria} disabled={!canWrite} onChange={(e) => setAcceptanceCriteria(e.target.value)} />
              </FormField>
              {canWrite && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', paddingTop: 10, borderTop: '1px solid var(--color-divider)' }}>
                  <input
                    ref={detailUploadRef}
                    type="file"
                    hidden
                    accept=".md,.markdown,.txt,.pdf,.docx,.pptx,.xlsx,.html,.htm"
                    onChange={(e) => { const file = e.target.files?.[0]; if (file) uploadDraftMutation.mutate(file); e.target.value = ''; }}
                  />
                  <Button variant="secondary" icon={<Save size={14} />} loading={saveDraftMutation.isPending} onClick={() => saveDraftMutation.mutate()}>保存草稿</Button>
                  <Button variant="secondary" icon={<Upload size={14} />} loading={uploadDraftMutation.isPending} onClick={() => detailUploadRef.current?.click()}>上传需求文档</Button>
                  <Button variant="primary" icon={<Save size={14} />} loading={publishMutation.isPending} onClick={() => publishMutation.mutate()}>
                    {detail.latest_release ? `发布 v${detail.latest_release.version + 1}` : '发布 v1'}
                  </Button>
                </div>
              )}
            </div>
            <aside style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div className="rr-panel">
                <h2 className="rr-card-title" style={{ marginBottom: 10 }}>需求信息</h2>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {[
                    { label: '发布标识', value: <span className="mono">{detail.release_code || '—'}</span> },
                    { label: '状态', value: <StatusBadge label={detail.latest_release ? '已发布' : '草稿'} tone={detail.latest_release ? 'success' : 'neutral'} size="small" /> },
                    { label: '最新版本', value: detail.latest_version ? `v${detail.latest_version}` : '—' },
                    { label: '同步状态', value: <StatusBadge label={syncBadge(detail.latest_sync_status).label} tone={syncBadge(detail.latest_sync_status).tone} size="small" /> },
                    { label: '更新时间', value: formatDateTime(detail.updated_at) },
                  ].map((row) => (
                    <div key={row.label} style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
                      <span style={{ flexShrink: 0, color: 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)', lineHeight: '22px' }}>{row.label}</span>
                      <span style={{ minWidth: 0, color: 'var(--color-text-primary)', fontSize: 'var(--text-sm)', textAlign: 'right', wordBreak: 'break-word', lineHeight: '22px' }}>{row.value}</span>
                    </div>
                  ))}
                </div>
              </div>
              <div className="rr-panel">
                <h2 className="rr-card-title" style={{ marginBottom: 8 }}>版本历史</h2>
                {releases.length === 0 ? <div className="rr-muted">尚未发布版本。</div> : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {releases.map((rel) => {
                      const badge = syncBadge(rel.sync_status);
                      return (
                        <div key={rel.id} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-sm)', padding: '8px 10px', fontSize: 'var(--text-xs)' }}>
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                            <strong>v{rel.version}</strong>
                            <StatusBadge label={badge.label} tone={badge.tone} size="small" />
                          </div>
                          <div className="rr-muted" style={{ marginTop: 4 }}>{rel.release_code} · {rel.published_at ? formatDateTime(rel.published_at) : '—'}</div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </aside>
          </div>
        )}
      </div>
    );
  }

  const items = requirementsQuery.data?.items ?? [];
  const totalRequirements = requirementsQuery.data?.total ?? items.length;
  const publishedCount = items.filter((item) => item.latest_release_id != null).length;
  const draftCount = items.length - publishedCount;
  const syncedCount = items.filter((item) => item.latest_release_id != null && item.latest_sync_status === 'synced').length;
  const statsLoading = requirementsQuery.isLoading;
  const columns: ColumnsType<RequirementDocumentSummary> = [
    {
      title: '需求标题',
      key: 'title',
      render: (_: unknown, record) => (
        <div style={{ minWidth: 0 }}>
          <Link to={`/requirements/${projectId}/${record.id}`} style={{ fontWeight: 600, color: 'var(--color-text-primary)' }}>
            {record.title || '未命名需求'}
          </Link>
          <div className="rr-muted mono" style={{ marginTop: 2, fontSize: 'var(--text-xs)' }}>{record.release_code || '未设置发布标识'}</div>
        </div>
      ),
    },
    {
      title: '状态',
      key: 'status',
      width: 92,
      render: (_: unknown, record) => (
        <StatusBadge label={record.latest_release_id ? '已发布' : '草稿'} tone={record.latest_release_id ? 'success' : 'neutral'} size="small" />
      ),
    },
    {
      title: '最新版本',
      key: 'version',
      width: 88,
      render: (_: unknown, record) => <span className="mono">{record.latest_version ? `v${record.latest_version}` : '—'}</span>,
    },
    {
      title: '同步状态',
      key: 'sync',
      width: 104,
      render: (_: unknown, record) => {
        if (!record.latest_release_id) return <span className="rr-muted">—</span>;
        const badge = syncBadge(record.latest_sync_status);
        return <StatusBadge label={badge.label} tone={badge.tone} size="small" />;
      },
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 156,
      render: (value: string | null) => <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{formatDateTime(value)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 84,
      render: (_: unknown, record) => (
        <Link to={`/requirements/${projectId}/${record.id}`} style={{ fontSize: 'var(--text-sm)' }}>查看</Link>
      ),
    },
  ];

  return (
    <div className="rr-page rr-page--workspace">
      <div className="rr-panel" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', padding: '12px 16px' }}>
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
          共 <strong>{statsLoading ? '—' : totalRequirements}</strong> 条需求
          <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
          已发布 <strong>{statsLoading ? '—' : publishedCount}</strong>
          <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
          草稿 <strong>{statsLoading ? '—' : draftCount}</strong>
          <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
          已同步 <strong>{statsLoading ? '—' : syncedCount}</strong>
        </span>
        <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {projectSelect}
          {perm.canWrite && <Button variant="primary" icon={<Plus size={14} />} onClick={() => { setNewError(''); setNewOpen(true); }}>新建需求</Button>}
        </span>
      </div>

      <div className="rr-panel rr-panel--flush">
        {requirementsQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton rows={5} /></div> : requirementsQuery.isError ? (
          <ErrorState title="需求列表加载失败" description="暂时无法获取需求列表，请稍后重试。" onRetry={() => void requirementsQuery.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon={<FileText size={22} />} title="暂无需求" description="新建需求草稿或导入需求归档，独立发布后即可供 dev Agent 查询。" />
        ) : (
          <Table<RequirementDocumentSummary>
            dataSource={items}
            columns={columns}
            rowKey="id"
            size="middle"
            pagination={false}
            scroll={{ x: 720 }}
          />
        )}
      </div>

      {perm.canManage && (
        <div className="rr-panel" style={{ marginTop: 16 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
            <FileArchive size={16} /><h2 className="rr-section-title">需求归档导入</h2>
          </div>
          <p className="rr-muted" style={{ marginBottom: 12 }}>上传包含需求文档的 zip 归档，预览后导入为需求草稿或直接发布版本。</p>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <input ref={archiveInputRef} type="file" accept=".zip,application/zip" hidden onChange={(e) => { void handleArchiveFile(e.target.files?.[0] ?? null); e.target.value = ''; }} />
            <Button variant="secondary" icon={<Upload size={13} />} loading={archiveBusy} onClick={() => archiveInputRef.current?.click()}>选择 zip 归档</Button>
            <span className="rr-muted">{archiveFile ? archiveFile.name : '尚未选择文件'}</span>
            {archiveFile && (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>
                <input type="checkbox" checked={archivePublish} onChange={(e) => setArchivePublish(e.target.checked)} /> 导入后立即发布
              </label>
            )}
            {archivePreview && (
              <Button variant="primary" size="sm" loading={archiveBusy} onClick={() => void handleArchiveImport()}>{archivePublish ? '导入并发布' : '导入为草稿'}</Button>
            )}
          </div>
          {archiveError && <div className="rr-banner error" role="alert" style={{ marginTop: 10 }}>{archiveError}</div>}
          {archivePreview && (
            <div style={{ marginTop: 12 }}>
              <div style={{ fontSize: 'var(--text-sm)', marginBottom: 8 }}>共 {archivePreview.summary.total} 个文档：新增 {archivePreview.summary.new}，更新 {archivePreview.summary.updated}，未变化 {archivePreview.summary.unchanged}</div>
              <div style={{ maxHeight: 220, overflow: 'auto', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)' }}>
                {archivePreview.documents.slice(0, 50).map((doc) => (
                  <div key={doc.relative_path} style={{ padding: '7px 10px', borderBottom: '1px solid var(--color-divider)', fontSize: 'var(--text-xs)' }}>
                    <div style={{ fontWeight: 500 }}>{doc.title}</div>
                    <div className="rr-muted">{doc.release_code} · 下一步 v{doc.next_version}{doc.unchanged ? ' · 未变化将跳过' : ''}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      <Modal
        open={newOpen}
        title="新建需求草稿"
        okText="保存需求草稿"
        cancelText="取消"
        confirmLoading={createDraftMutation.isPending}
        onCancel={() => setNewOpen(false)}
        onOk={() => createDraftMutation.mutate()}
        width={640}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {newError && <div className="rr-banner error" role="alert">{newError}</div>}
          <FormField label="需求标题" required htmlFor="new-req-title">
            <input id="new-req-title" className="knowledge-input" value={newTitle} onChange={(e) => setNewTitle(e.target.value)} />
          </FormField>
          <FormField label="需求正文" help="直接填写正文，或选择文档解析生成草稿" htmlFor="new-req-content">
            <textarea id="new-req-content" className="knowledge-input" style={{ minHeight: 180, padding: '10px 12px', resize: 'vertical' }} value={newContent} onChange={(e) => setNewContent(e.target.value)} />
          </FormField>
          <FormField label="或上传需求文档" htmlFor="new-req-file">
            <input id="new-req-file" type="file" accept=".md,.markdown,.txt,.pdf,.docx,.pptx,.xlsx,.html,.htm" onChange={(e) => setNewFile(e.target.files?.[0] ?? null)} />
          </FormField>
        </div>
      </Modal>
    </div>
  );
}
