import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Drawer, Dropdown, message } from 'antd';
import { AlertTriangle, Clock3, Copy, Database, FileArchive, MoreHorizontal, Plus, RefreshCw, Rocket, Trash2, Upload } from 'lucide-react';
import { getCognition } from '@/api/cognition';
import { rebuildProjectKnowledge } from '@/api/knowledge';
import {
  cancelCognitionBuildTask,
  createCognitionBuildTask,
  createProjectSource,
  deleteProjectSource,
  importRequirementArchive,
  listCognitionBuildTasks,
  listProjectSources,
  previewRequirementArchive,
  scanProjectProfile,
  type CognitionBuildTask,
  type ProjectSource,
  type ProjectSourceCreateRequest,
  type RequirementArchivePreview,
} from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import Skeleton from '@/components/ui/Skeleton';
import TaskFeedback from '@/components/ui/TaskFeedback';
import IconButton from '@/components/ui/IconButton';
import JsonViewer from '@/components/ui/JsonViewer';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, shortId } from '@/utils/format';
import { indexStatusConfig, sourceTypeConfig, taskStepLabels } from '@/constants/statusMappings';
import type { TaskFamily } from '@/utils/taskFeedback';

interface LocalTaskFeedback {
  family: TaskFamily;
  status: string;
  title: string;
  message?: string;
  startedAt?: string;
  finishedAt?: string;
  taskId?: string;
}

const initialForm: ProjectSourceCreateRequest = {
  source_key: '', source_type: 'git', location: '', branch: '', pinned_commit: '', exclude_patterns: [], index_git: true, is_active: true,
};

export default function ProjectSourcesPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const canManage = perm.canManage;
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [form, setForm] = useState<ProjectSourceCreateRequest>(initialForm);
  const [excludeText, setExcludeText] = useState('');
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [taskFeedback, setTaskFeedback] = useState<LocalTaskFeedback | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ProjectSource | null>(null);
  const [cancelTarget, setCancelTarget] = useState<CognitionBuildTask | null>(null);
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const [archivePreview, setArchivePreview] = useState<RequirementArchivePreview | null>(null);
  const [archivePublish, setArchivePublish] = useState(true);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [archiveError, setArchiveError] = useState('');

  const cognitionQuery = useQuery({ queryKey: ['project-cognition', projectId], queryFn: () => getCognition(projectId), enabled: !!projectId, retry: false });
  const sourcesQuery = useQuery({ queryKey: ['project-sources', projectId], queryFn: () => listProjectSources(projectId), enabled: !!projectId, retry: false });
  const tasksQuery = useQuery({
    queryKey: ['cognition-build-tasks', projectId],
    queryFn: () => listCognitionBuildTasks(projectId, { limit: 10 }),
    enabled: !!projectId,
    retry: false,
    refetchInterval: (q) => (q.state.data?.items ?? []).some((t) => t.status === 'pending' || t.status === 'running') ? 3000 : false,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['project-sources', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['cognition-build-tasks', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
  };
  const nowLabel = () => new Date().toLocaleTimeString('zh-CN', { hour12: false });

  const scanMutation = useMutation({
    mutationFn: async () => {
      const scan = await scanProjectProfile(projectId);
      try {
        const rebuild = await rebuildProjectKnowledge(projectId);
        return { scan, rebuild, rebuildError: '' };
      } catch (err) {
        return { scan, rebuild: null, rebuildError: extractErrorMessage(err, '生成画像候选失败') };
      }
    },
    onMutate: () => setTaskFeedback({ family: 'profile_scan', status: 'running', title: '扫描项目画像', startedAt: nowLabel() }),
    onSuccess: ({ scan, rebuild, rebuildError }) => {
      const warnings = scan.warnings ?? [];
      const rebuildMessage = rebuildError || (rebuild?.status === 'noop'
        ? '画像候选已是最新'
        : rebuild?.pending
          ? `已生成 ${rebuild.pending} 条画像候选，待审批后展示`
          : rebuild?.batch_id ? '画像候选已提交' : '');
      const parts = [rebuildMessage, warnings.length ? `提示：${warnings.join('；')}` : ''].filter(Boolean);
      setTaskFeedback({
        family: 'profile_scan',
        status: warnings.length || rebuildError ? 'warning' : 'success',
        title: '扫描项目画像',
        message: parts.join('；') || '扫描完成',
        startedAt: taskFeedback?.startedAt,
        finishedAt: nowLabel(),
      });
      invalidate();
      void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
    },
    onError: (err) => { setTaskFeedback({ family: 'profile_scan', status: 'error', title: '扫描项目画像', message: extractErrorMessage(err, '扫描项目画像失败'), startedAt: taskFeedback?.startedAt, finishedAt: nowLabel() }); message.error('扫描项目画像失败'); },
  });
  const buildMutation = useMutation({
    mutationFn: () => createCognitionBuildTask(projectId, { trigger: 'manual' }),
    onSuccess: (task) => { message.success('认知构建任务已创建'); setTaskFeedback({ family: 'index', status: 'running', title: '认知构建', message: `任务 ${shortId(task.task_id)} 已进入队列，可在下方任务列表查看步骤进度。`, startedAt: nowLabel(), taskId: task.task_id }); invalidate(); },
    onError: (err) => { setTaskFeedback({ family: 'index', status: 'error', title: '认知构建', message: extractErrorMessage(err, '创建认知构建任务失败'), startedAt: nowLabel(), finishedAt: nowLabel() }); message.error(extractErrorMessage(err, '创建认知构建任务失败')); },
  });
  const tasks = tasksQuery.data?.items ?? [];
  useEffect(() => {
    const taskId = taskFeedback?.taskId;
    if (!taskId) return;
    const task = tasks.find((item) => item.task_id === taskId);
    if (!task || task.status === 'pending' || task.status === 'running') return;
    const status = task.status === 'succeeded' ? 'success' : task.status === 'failed' ? 'error' : task.status === 'cancelled' ? 'cancelled' : 'warning';
    setTaskFeedback((prev) => {
      if (!prev || prev.taskId !== taskId) return prev;
      return {
        ...prev,
        status,
        message: task.error || (task.warnings?.length ? `提示：${task.warnings.slice(0, 3).join('；')}` : status === 'success' ? '认知构建完成' : undefined),
        finishedAt: task.finished_at ?? task.updated_at ?? nowLabel(),
      };
    });
  }, [tasks, taskFeedback?.taskId]);
  const cancelMutation = useMutation({
    mutationFn: (taskId: string) => cancelCognitionBuildTask(projectId, taskId),
    onSuccess: () => { message.success('任务已取消'); setCancelTarget(null); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '取消任务失败')),
  });
  const createSourceMutation = useMutation({
    mutationFn: () => createProjectSource(projectId, {
      ...form,
      source_key: form.source_key.trim(),
      location: (form.location ?? '').trim(),
      branch: (form.branch ?? '').trim() || null,
      pinned_commit: (form.pinned_commit ?? '').trim() || null,
      exclude_patterns: excludeText.split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean),
    }),
    onSuccess: () => { message.success('数据源已添加'); setDrawerOpen(false); setForm(initialForm); setExcludeText(''); setFormErrors({}); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '添加数据源失败')),
  });
  const deleteSourceMutation = useMutation({
    mutationFn: (sourceId: string) => deleteProjectSource(projectId, sourceId),
    onSuccess: () => { message.success('数据源已移除'); setDeleteTarget(null); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '移除数据源失败')),
  });

  const submitSource = () => {
    const errs: Record<string, string> = {};
    if (!form.source_key.trim()) errs.sourceKey = '请填写数据源标识';
    if (!(form.location ?? '').trim()) errs.location = '请填写仓库地址或本地路径';
    if (form.source_type === 'git' && !/^https?:\/\//.test((form.location ?? '').trim())) errs.location = 'Git 仓库地址需以 http:// 或 https:// 开头';
    setFormErrors(errs);
    if (Object.keys(errs).length) return;
    createSourceMutation.mutate();
  };

  const handleArchiveFile = async (file: File | null) => {
    setArchiveError('');
    setArchiveFile(file);
    setArchivePreview(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.zip')) { setArchiveError('仅支持 .zip 需求归档文件'); setArchiveFile(null); return; }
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
    if (!archiveFile) return;
    setArchiveBusy(true);
    setArchiveError('');
    try {
      const result = await importRequirementArchive(projectId, archiveFile, archivePublish);
      message.success(`需求归档导入完成：新增/更新 ${result.summary.created}，未变化 ${result.summary.unchanged}${archivePublish ? `，已发布 ${result.summary.published}` : ''}`);
      setArchiveFile(null);
      setArchivePreview(null);
      invalidate();
      void queryClient.invalidateQueries({ queryKey: ['knowledge-assets', projectId] });
    } catch (err) {
      setArchiveError(extractErrorMessage(err, '需求归档导入失败'));
    } finally {
      setArchiveBusy(false);
    }
  };

  const sources = sourcesQuery.data?.items ?? [];
  const hasRunningTask = tasks.some((t) => t.status === 'pending' || t.status === 'running');
  const latestTask = tasks[0];
  const sourceTypes = Array.from(new Set(sources.map((s) => s.source_type)));

  return (
    <div className="rr-page">
      <PageHeader
        level={2}
        title="数据源"
        subtitle="管理项目认知的输入资料；同步后依次执行代码索引、依赖提取、画像扫描与认知构建。"
        actions={canManage ? <Button variant="primary" icon={<Plus size={14} />} onClick={() => { setForm(initialForm); setExcludeText(''); setFormErrors({}); setDrawerOpen(true); }}>新增数据源</Button> : undefined}
      />

      {!canManage && <div className="rr-banner info">当前角色仅可查看数据源与构建任务；新增、同步与构建需项目管理员（canManage）权限。</div>}

      <div className="rr-panel rr-panel--flush">
        <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <div className="rr-toolbar">
            <Database size={15} /><strong style={{ fontSize: 'var(--text-sm)' }}>已配置数据源（{sources.length}）</strong>
            {sourceTypes.map((type) => <StatusBadge key={type} label={`${sourceTypeConfig[type]?.label ?? type} ${sources.filter((s) => s.source_type === type).length}`} tone={sourceTypeConfig[type]?.tone ?? 'neutral'} size="small" />)}
          </div>
          <span className="rr-muted">{cognitionQuery.data ? `画像扫描：${cognitionQuery.data.sources.length} 个来源 · 索引状态 ${indexStatusConfig[cognitionQuery.data.sources[0]?.index_status ?? '']?.label ?? '—'}` : '画像状态加载中'}</span>
        </div>
        {sourcesQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton rows={4} /></div> : sourcesQuery.isError ? (
          <ErrorState title="数据源加载失败" description="暂时无法获取数据源配置。" onRetry={() => void sourcesQuery.refetch()} />
        ) : sources.length === 0 ? (
          <EmptyState icon={<Database size={22} />} title="尚未配置数据源" description={canManage ? '点击“新增数据源”配置固定 commit 的仓库，或导入需求归档。' : '项目尚未配置数据源。'} actions={canManage ? <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => setDrawerOpen(true)}>新增数据源</Button> : undefined} />
        ) : (
          <div>
            {sources.map((src) => {
              const typeCfg = sourceTypeConfig[src.source_type] ?? { label: src.source_type, tone: 'neutral' as const };
              const commit = src.last_indexed_commit || src.pinned_commit;
              const menuItems = [
                { key: 'copy', icon: <Copy size={13} />, label: '复制仓库地址', onClick: () => { void navigator.clipboard?.writeText(src.location ?? ''); message.success('仓库地址已复制'); } },
                ...(canManage ? [{ type: 'divider' as const }, { key: 'delete', danger: true, icon: <Trash2 size={13} />, label: '移除数据源', onClick: () => setDeleteTarget(src) }] : []),
              ];
              return (
                <article key={src.id} className="rr-list-row" style={{ padding: '12px 16px', alignItems: 'flex-start' }}>
                  <div className="rr-list-row-main">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 'var(--text-base)' }}>{src.source_key}</strong>
                      <StatusBadge label={typeCfg.label} tone={typeCfg.tone} size="small" />
                      <StatusBadge label={src.is_active ? '正常' : '已停用'} tone={src.is_active ? 'success' : 'neutral'} size="small" />
                      {src.last_indexed_at && <span className="rr-muted">最近索引 {formatDateTime(src.last_indexed_at)}</span>}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 5, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                      {src.branch && <span>分支 <code className="mono">{src.branch}</code></span>}
                      {commit && (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }} title={commit}>
                          commit <code className="mono">{shortId(commit, 8)}</code>
                          <button type="button" className="rr-copy-btn" aria-label="复制 commit" onClick={() => { void navigator.clipboard?.writeText(commit); message.success('commit 已复制'); }}><Copy size={11} /></button>
                        </span>
                      )}
                      {src.index_git && <StatusBadge label="摄取 Git 历史" tone="neutral" size="small" />}
                    </div>
                    <details style={{ marginTop: 8 }}>
                      <summary style={{ cursor: 'pointer', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>技术详情</summary>
                      <div style={{ marginTop: 6 }}>
                        <JsonViewer value={{ id: src.id, location: src.location, branch: src.branch, pinned_commit: src.pinned_commit, last_indexed_commit: src.last_indexed_commit, exclude_patterns: src.exclude_patterns, include_patterns: src.include_patterns }} summary="查看配置字段" maxLines={6} />
                      </div>
                    </details>
                  </div>
                  <div className="rr-toolbar" style={{ flexShrink: 0 }}>
                    <Button variant="ghost" size="sm" icon={<Copy size={12} />} onClick={() => { void navigator.clipboard?.writeText(src.location ?? ''); message.success('仓库地址已复制'); }}>复制地址</Button>
                    <Dropdown menu={{ items: menuItems }} trigger={['click']} placement="bottomRight">
                      <span><IconButton label={`更多操作：${src.source_key}`} variant="secondary"><MoreHorizontal size={15} /></IconButton></span>
                    </Dropdown>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      <div className="rr-panel" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 3 }}>构建与索引</h2>
            <p className="rr-muted">认知构建异步执行代码索引、Git 历史、需求关联与治理重算；扫描画像会同时生成待审批的画像候选。</p>
          </div>
          {canManage && (
            <div className="rr-toolbar">
              <Button variant="accent" icon={<Rocket size={14} />} loading={buildMutation.isPending} disabled={hasRunningTask || sources.length === 0} onClick={() => { setTaskFeedback(null); buildMutation.mutate(); }}>
                {hasRunningTask ? '构建任务运行中…' : '启动认知构建'}
              </Button>
              <Button variant="secondary" icon={<RefreshCw size={13} />} loading={scanMutation.isPending} disabled={scanMutation.isPending} onClick={() => { setTaskFeedback(null); scanMutation.mutate(); }}>扫描画像</Button>
            </div>
          )}
        </div>
        {sources.length === 0 && canManage && <div className="rr-banner warning">请先新增至少一个数据源，再启动认知构建。</div>}
        {taskFeedback && (
          <TaskFeedback family={taskFeedback.family} status={taskFeedback.status} title={taskFeedback.title} message={taskFeedback.message} startedAt={taskFeedback.startedAt} finishedAt={taskFeedback.finishedAt} />
        )}
        {latestTask && (
          <div className="rr-panel" style={{ background: 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <Clock3 size={15} style={{ color: 'var(--color-text-tertiary)' }} />
            <span style={{ fontSize: 'var(--text-sm)' }}>最近构建：<strong>{latestTask.status === 'succeeded' ? '成功' : latestTask.status === 'failed' ? '失败' : latestTask.status === 'running' ? '执行中' : latestTask.status === 'pending' ? '排队中' : latestTask.status === 'cancelled' ? '已取消' : latestTask.status}</strong></span>
            <span className="rr-muted">{formatDateTime(latestTask.started_at ?? latestTask.created_at)} · 触发方式 {latestTask.trigger === 'manual' ? '手动' : latestTask.trigger || '自动'}</span>
            {latestTask.error && <span style={{ color: 'var(--state-error)', fontSize: 'var(--text-xs)' }}>失败原因：{latestTask.error}</span>}
          </div>
        )}
        {tasksQuery.isLoading ? <Skeleton rows={3} /> : tasksQuery.isError ? (
          <ErrorState compact title="构建任务加载失败" description="暂时无法获取认知构建任务列表。" onRetry={() => void tasksQuery.refetch()} />
        ) : tasks.length === 0 ? (
          <EmptyState compact icon={<Rocket size={20} />} title="暂无构建任务" description="启动认知构建或扫描画像后，任务步骤与错误会展示在这里。" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {tasks.map((task) => {
              const statusTone = task.status === 'succeeded' ? 'success' : task.status === 'failed' ? 'error' : task.status === 'running' ? 'accent' : task.status === 'cancelled' ? 'neutral' : 'warning';
              const statusLabel = task.status === 'succeeded' ? '成功' : task.status === 'failed' ? '失败' : task.status === 'running' ? '执行中' : task.status === 'pending' ? '排队中' : task.status === 'cancelled' ? '已取消' : task.status;
              const runLabel = (s: string) => s === 'succeeded' ? '完成' : s === 'failed' ? '失败' : s === 'running' ? '执行中' : s === 'pending' ? '等待' : s === 'skipped' ? '跳过' : s === 'cancelled' ? '已取消' : s;
              return (
                <article key={task.task_id} className="rr-panel" style={{ padding: '10px 12px', background: 'var(--color-bg)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <StatusBadge label={statusLabel} tone={statusTone as never} dot={task.status === 'running'} />
                    <span style={{ fontSize: 'var(--text-sm)', fontWeight: 500 }}>{formatDateTime(task.started_at ?? task.created_at)}</span>
                    <span className="rr-muted">{task.trigger === 'manual' ? '手动触发' : task.trigger || '自动触发'} · {task.steps.length} 个步骤</span>
                    <span className="rr-muted" style={{ marginLeft: 'auto' }}>{shortId(task.task_id, 8)}</span>
                    {canManage && (task.status === 'pending' || task.status === 'running') && (
                      <Button variant="danger" size="sm" onClick={() => setCancelTarget(task)}>取消任务</Button>
                    )}
                    {canManage && task.status === 'failed' && (
                      <Button variant="secondary" size="sm" loading={scanMutation.isPending} onClick={() => { setTaskFeedback(null); scanMutation.mutate(); }}>重试扫描</Button>
                    )}
                  </div>
                  {task.error && <div role="alert" style={{ marginTop: 6, color: 'var(--state-error)', fontSize: 'var(--text-xs)' }}>失败原因：{task.error}</div>}
                  {task.warnings?.length > 0 && <div style={{ marginTop: 6, color: 'var(--state-warning)', fontSize: 'var(--text-xs)' }}><AlertTriangle size={12} /> 提示：{task.warnings.slice(0, 3).join('；')}</div>}
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                    {task.steps.map((step) => (
                      <StatusBadge key={step.step_key} label={`${taskStepLabels[step.step_key] ?? step.step_key} · ${runLabel(step.status)}`} tone={step.status === 'failed' ? 'error' : step.status === 'succeeded' ? 'success' : step.status === 'running' ? 'accent' : 'neutral'} size="small" title={step.error ?? step.step_key} />
                    ))}
                  </div>
                  <details style={{ marginTop: 8 }}>
                    <summary style={{ cursor: 'pointer', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>技术详情（步骤键与原始状态）</summary>
                    <div style={{ marginTop: 6 }}><JsonViewer value={{ task_id: task.task_id, trigger: task.trigger, status: task.status, steps: task.steps.map((s) => ({ step_key: s.step_key, status: s.status, processed: s.processed, total: s.total, error: s.error })) }} summary="展开原始任务字段" maxLines={8} /></div>
                  </details>
                </article>
              );
            })}
          </div>
        )}
      </div>

      {canManage && (
        <div className="rr-panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
            <FileArchive size={16} /><h2 className="rr-section-title">需求归档导入</h2>
          </div>
          <p className="rr-muted" style={{ marginBottom: 12 }}>上传包含需求文档（Markdown/PDF/DOCX/PPTX/XLSX/HTML/TXT）的 zip 归档，预览后导入为需求版本并同步知识投影（唯一入口，已从知识资产迁移至此）。</p>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <input ref={archiveInputRef} type="file" accept=".zip,application/zip" hidden onChange={(e) => { void handleArchiveFile(e.target.files?.[0] ?? null); e.target.value = ''; }} />
            <Button variant="secondary" icon={<Upload size={13} />} loading={archiveBusy} onClick={() => archiveInputRef.current?.click()}>选择 zip 归档</Button>
            <span className="rr-muted">{archiveFile ? archiveFile.name : '尚未选择文件'}</span>
            {archiveFile && (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>
                <Checkbox checked={archivePublish} onChange={(e) => setArchivePublish(e.target.checked)} /> 导入后立即发布
              </label>
            )}
            {archivePreview && (
              <Button variant="primary" size="sm" loading={archiveBusy} onClick={() => void handleArchiveImport()}>{archivePublish ? '导入并发布' : '导入为草稿'}</Button>
            )}
          </div>
          {archiveError && <div className="rr-banner error" role="alert" style={{ marginTop: 10 }}>{archiveError}</div>}
          {archiveBusy && !archivePreview && <div style={{ marginTop: 10 }}><Skeleton rows={2} /></div>}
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
                {archivePreview.documents.length > 50 && <div className="rr-muted" style={{ padding: 8 }}>仅展示前 50 个文档，导入时会处理全部。</div>}
              </div>
            </div>
          )}
        </div>
      )}

      <Drawer
        title="新增数据源"
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        width={520}
        footer={
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <Button variant="ghost" onClick={() => setDrawerOpen(false)}>取消</Button>
            <Button variant="primary" loading={createSourceMutation.isPending} onClick={submitSource}>保存数据源</Button>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <FormField label="数据源标识" required error={formErrors.sourceKey} help="作为路径前缀，例如 insurance-service" htmlFor="source-key">
            <input id="source-key" className="knowledge-input" value={form.source_key} onChange={(e) => { setForm((f) => ({ ...f, source_key: e.target.value })); setFormErrors((er) => ({ ...er, sourceKey: '' })); }} placeholder="如 insurance-service" />
          </FormField>
          <FormField label="类型" required htmlFor="source-type">
            <select id="source-type" className="knowledge-select" style={{ width: '100%' }} value={form.source_type} onChange={(e) => setForm((f) => ({ ...f, source_type: e.target.value as ProjectSourceCreateRequest['source_type'] }))}>
              <option value="git">Git 仓库</option>
              <option value="upload">项目上传目录</option>
            </select>
          </FormField>
          <FormField label={form.source_type === 'git' ? '仓库地址' : '项目上传目录路径'} required error={formErrors.location} htmlFor="source-location">
            <input id="source-location" className="knowledge-input" value={form.location ?? ''} onChange={(e) => { setForm((f) => ({ ...f, location: e.target.value })); setFormErrors((er) => ({ ...er, location: '' })); }} placeholder={form.source_type === 'git' ? 'https://…' : '/app/data/projects/…'} />
          </FormField>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <FormField label="分支" htmlFor="source-branch"><input id="source-branch" className="knowledge-input" value={form.branch ?? ''} onChange={(e) => setForm((f) => ({ ...f, branch: e.target.value }))} placeholder="可选，如 main" /></FormField>
            <FormField label="固定 commit SHA" htmlFor="source-commit"><input id="source-commit" className="knowledge-input mono" value={form.pinned_commit ?? ''} onChange={(e) => setForm((f) => ({ ...f, pinned_commit: e.target.value }))} placeholder="推荐填写固定 commit" /></FormField>
          </div>
          <FormField label="排除 glob" help="每行或逗号分隔，如 **/migrations/**, **/__pycache__/**" htmlFor="source-exclude">
            <textarea id="source-exclude" className="knowledge-input" style={{ height: 72, padding: '8px 10px' }} value={excludeText} onChange={(e) => setExcludeText(e.target.value)} />
          </FormField>
          <Checkbox checked={form.index_git ?? true} onChange={(e) => setForm((f) => ({ ...f, index_git: e.target.checked }))}>摄取 Git 历史</Checkbox>
          {createSourceMutation.isError && <div className="rr-banner error">{extractErrorMessage(createSourceMutation.error, '保存数据源失败')}</div>}
        </div>
      </Drawer>

      <ConfirmDialog open={!!deleteTarget} title={`移除数据源「${deleteTarget?.source_key ?? ''}」？`} description="移除后该仓库产生的代码索引、依赖、关联与提交记录会标记为过期，不再作为当前事实参与影响分析。" impact="此操作不可在界面撤销。" confirmText="确认移除" danger loading={deleteSourceMutation.isPending} onCancel={() => setDeleteTarget(null)} onConfirm={() => { if (deleteTarget) deleteSourceMutation.mutate(deleteTarget.id); }} />
      <ConfirmDialog open={!!cancelTarget} title="取消当前认知构建任务？" description="取消后任务将停止继续执行后续步骤，已完成步骤的结果保留。" confirmText="确认取消任务" danger loading={cancelMutation.isPending} onCancel={() => setCancelTarget(null)} onConfirm={() => { if (cancelTarget) cancelMutation.mutate(cancelTarget.task_id); }} />
    </div>
  );
}
