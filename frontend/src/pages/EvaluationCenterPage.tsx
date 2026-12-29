import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Download, FileUp, Lock, Pencil, Plus, RefreshCw, Search } from 'lucide-react';
import {
  createEvaluationTask,
  exportEvaluationPack,
  getEvaluationReport,
  importEvaluationPack,
  listEvaluationRuns,
  listEvaluationTasks,
  lockEvaluationTask,
  updateEvaluationTask,
  type EvaluationReport,
  type EvaluationRun,
  type EvaluationTask,
  type EvaluationTaskInput,
} from '@/api/evaluation';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import Segmented from '@/components/ui/Segmented';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatDurationMs, formatNumber, formatScorePercent, shortId } from '@/utils/format';
import {
  evaluationArmLabels,
  evaluationCategoryLabels,
  evaluationSplitLabels,
  evaluationStatusLabels,
} from '@/constants/statusMappings';

const METRIC_LABELS: Record<string, string> = {
  recall: '召回率',
  precision: '精确率',
  citation_accuracy: '引用准确率',
  evidence_coverage: '证据覆盖率',
  f1: 'F1',
  accuracy: '准确率',
  overall: '综合得分',
  pass_rate: '通过率',
};

const EMPTY_FORM = {
  task_key: '',
  category: 'requirement_change',
  title: '',
  prompt: '',
  difficulty: 'medium',
  split: 'dev' as 'dev' | 'holdout',
  status: 'draft' as 'draft' | 'reviewed' | 'locked',
  repo_scope: '',
  gold_items: '[]',
  rubric: '{}',
  exclusion_list: '',
};

function parseJsonField(value: string, label: string): unknown {
  try {
    return JSON.parse(value || (label === '[]' ? '[]' : '{}'));
  } catch {
    throw new Error(`${label} 不是合法 JSON`);
  }
}

function taskCategoryLabel(category: string): string {
  return evaluationCategoryLabels[category] ?? category;
}

function renderScore(score: unknown): string {
  return formatScorePercent(score);
}

export default function EvaluationCenterPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const perm = usePermission(projectId);
  const canManage = perm.canManage;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = searchParams.get('tab') === 'runs' ? 'runs' : 'tasks';
  const q = searchParams.get('q') ?? '';
  const category = searchParams.get('category') ?? '';
  const taskStatus = searchParams.get('status') ?? '';
  const arm = searchParams.get('arm') ?? '';
  const taskFilter = searchParams.get('task') ?? '';
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);
  const includeHoldout = canManage && searchParams.get('holdout') === '1';
  const [searchInput, setSearchInput] = useState(q);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<EvaluationTask | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [lockTarget, setLockTarget] = useState<EvaluationTask | null>(null);
  const importInputRef = useRef<HTMLInputElement>(null);
  const [importing, setImporting] = useState(false);

  useEffect(() => { if (!canManage) return; }, [canManage]);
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

  const updateParams = (updates: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    Object.entries(updates).forEach(([k, v]) => { if (v == null || v === '') next.delete(k); else next.set(k, v); });
    setSearchParams(next, { replace: true });
  };

  const tasksQuery = useQuery({
    queryKey: ['evaluation-tasks', projectId, includeHoldout],
    queryFn: () => listEvaluationTasks(projectId, { include_holdout: includeHoldout }),
    enabled: !!projectId,
    retry: false,
  });
  const runsQuery = useQuery({
    queryKey: ['evaluation-runs', projectId],
    queryFn: () => listEvaluationRuns(projectId, { limit: 500, offset: 0 }),
    enabled: !!projectId && tab === 'runs',
    retry: false,
  });
  const reportQuery = useQuery({
    queryKey: ['evaluation-report', projectId, includeHoldout],
    queryFn: () => getEvaluationReport(projectId, includeHoldout),
    enabled: !!projectId && tab === 'runs',
    retry: false,
  });

  const tasks = useMemo(() => tasksQuery.data?.items ?? [], [tasksQuery.data]);
  const taskMap = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const filteredTasks = useMemo(() => {
    const kw = q.trim().toLowerCase();
    return tasks.filter((task) => {
      if (category && task.category !== category) return false;
      if (taskStatus && task.status !== taskStatus) return false;
      if (kw && !`${task.title} ${task.prompt} ${task.task_key} ${taskCategoryLabel(task.category)}`.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [tasks, q, category, taskStatus]);
  const taskPageSize = 10;
  const taskPages = Math.max(1, Math.ceil(filteredTasks.length / taskPageSize));
  const taskPageItems = filteredTasks.slice((Math.min(page, taskPages) - 1) * taskPageSize, Math.min(page, taskPages) * taskPageSize);
  const categories = useMemo(() => Array.from(new Set([...Object.keys(evaluationCategoryLabels), ...tasks.map((t) => t.category)])), [tasks]);

  const runs = useMemo(() => runsQuery.data?.items ?? [], [runsQuery.data]);
  const filteredRuns = useMemo(() => runs.filter((run) => {
    if (arm && run.arm !== arm) return false;
    if (taskFilter && run.task_id !== taskFilter) return false;
    if (q.trim()) {
      const task = taskMap.get(run.task_id);
      const kw = q.trim().toLowerCase();
      if (!`${task?.title ?? ''} ${run.model ?? ''} ${run.arm}`.toLowerCase().includes(kw)) return false;
    }
    return true;
  }), [runs, arm, taskFilter, q, taskMap]);
  const runPageSize = 20;
  const runPages = Math.max(1, Math.ceil(filteredRuns.length / runPageSize));
  const runPage = Math.min(page, runPages);
  const runPageItems = filteredRuns.slice((runPage - 1) * runPageSize, runPage * runPageSize);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['evaluation-tasks', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['evaluation-runs', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['evaluation-report', projectId] });
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      let goldItems: unknown;
      let rubric: unknown;
      try { goldItems = parseJsonField(form.gold_items, '[]'); if (!Array.isArray(goldItems)) throw new Error('金标条目必须是 JSON 数组'); } catch (err) { throw new Error(`金标条目：${err instanceof Error ? err.message : '格式错误'}`); }
      try { rubric = parseJsonField(form.rubric, '{}'); if (!rubric || typeof rubric !== 'object' || Array.isArray(rubric)) throw new Error('必须为 JSON 对象'); } catch (err) { throw new Error(`评分标准（Rubric）：${err instanceof Error ? err.message : '格式错误'}`); }
      const payload: EvaluationTaskInput = {
        task_key: form.task_key.trim(),
        category: form.category,
        title: form.title.trim(),
        prompt: form.prompt.trim(),
        difficulty: form.difficulty,
        split: form.split,
        status: form.status,
        repo_scope: form.repo_scope.split(',').map((s) => s.trim()).filter(Boolean),
        gold_items: goldItems as EvaluationTaskInput['gold_items'],
        rubric: rubric as Record<string, unknown>,
        exclusion_list: form.exclusion_list.split(',').map((s) => s.trim()).filter(Boolean),
      };
      if (editing) return updateEvaluationTask(projectId, editing.id, payload);
      return createEvaluationTask(projectId, payload);
    },
    onSuccess: () => {
      message.success(editing ? '评测任务已更新' : '评测任务已创建');
      setModalOpen(false);
      setEditing(null);
      setFormErrors({});
      invalidate();
    },
    onError: (err) => message.error(extractErrorMessage(err, '保存评测任务失败')),
  });
  const lockMutation = useMutation({
    mutationFn: (taskId: string) => lockEvaluationTask(projectId, taskId),
    onSuccess: () => { message.success('评测任务已锁定'); setLockTarget(null); invalidate(); },
    onError: (err) => message.error(extractErrorMessage(err, '锁定任务失败')),
  });

  const validateForm = () => {
    const errs: Record<string, string> = {};
    if (!form.task_key.trim()) errs.task_key = '请填写任务标识';
    if (!form.title.trim()) errs.title = '请填写任务标题';
    if (!form.prompt.trim()) errs.prompt = '请填写评测提示词';
    setFormErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormErrors({});
    setModalOpen(true);
  };
  const openEdit = (task: EvaluationTask) => {
    setEditing(task);
    setForm({
      task_key: task.task_key,
      category: task.category,
      title: task.title,
      prompt: task.prompt,
      difficulty: task.difficulty,
      split: task.split,
      status: task.status,
      repo_scope: (task.repo_scope ?? []).join(', '),
      gold_items: JSON.stringify(task.gold_items ?? [], null, 2),
      rubric: JSON.stringify(task.rubric ?? {}, null, 2),
      exclusion_list: (task.exclusion_list ?? []).join(', '),
    });
    setFormErrors({});
    setModalOpen(true);
  };

  const handleImport = async (file: File | null) => {
    if (!file) return;
    setImporting(true);
    try {
      const parsed = JSON.parse(await file.text()) as { tasks?: EvaluationTaskInput[] } | EvaluationTaskInput[];
      const pack = Array.isArray(parsed) ? parsed : parsed.tasks;
      if (!Array.isArray(pack)) throw new Error('文件中缺少 tasks 数组');
      const res = await importEvaluationPack(projectId, pack);
      message.success(`导入完成：新增 ${res.created}，更新 ${res.updated}，跳过 ${res.skipped}${res.errors.length ? `，错误 ${res.errors.length}` : ''}`);
      invalidate();
    } catch (err) {
      message.error(extractErrorMessage(err, '导入评测包失败'));
    } finally {
      setImporting(false);
      if (importInputRef.current) importInputRef.current.value = '';
    }
  };
  const handleExport = async () => {
    try {
      const res = await exportEvaluationPack(projectId, includeHoldout);
      const blob = new Blob([JSON.stringify(res, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `evaluation-pack-${projectId.slice(0, 8)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      message.success('评测包已导出');
    } catch (err) {
      message.error(extractErrorMessage(err, '导出评测包失败'));
    }
  };

  const taskColumns: ColumnsType<EvaluationTask> = [
    { title: '任务', key: 'task', width: 260, render: (_: unknown, t) => <div><div style={{ fontWeight: 500 }}>{t.title}</div><div className="rr-muted">{t.task_key}</div></div> },
    { title: '类别', dataIndex: 'category', key: 'category', width: 104, render: (v: string) => <StatusBadge label={taskCategoryLabel(v)} tone="info" size="small" /> },
    { title: '数据集', dataIndex: 'split', key: 'split', width: 86, render: (v: string) => <StatusBadge label={evaluationSplitLabels[v] ?? v} tone={v === 'holdout' ? 'warning' : 'neutral'} size="small" /> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 84, render: (v: string) => <StatusBadge label={evaluationStatusLabels[v] ?? v} tone={v === 'locked' ? 'success' : v === 'reviewed' ? 'info' : 'neutral'} size="small" /> },
    { title: '金标', key: 'gold', width: 82, render: (_: unknown, t) => <span>金标 {t.gold_items?.length ?? 0} 条</span> },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated', width: 136, render: (v: string | null) => <span className="rr-muted">{formatDateTime(v)}</span> },
    ...(canManage ? [{
      title: '操作',
      key: 'action',
      width: 158,
      render: (_: unknown, t: EvaluationTask) => (
        <div className="rr-inline-actions">
          <Button variant="ghost" size="sm" icon={<Pencil size={12} />} disabled={t.status === 'locked'} onClick={() => openEdit(t)}>编辑</Button>
          {t.status !== 'locked' && <Button variant="secondary" size="sm" icon={<Lock size={12} />} onClick={() => setLockTarget(t)}>锁定</Button>}
        </div>
      ),
    }] : []),
  ];

  const runColumns: ColumnsType<EvaluationRun> = [
    { title: '任务', key: 'task', width: 230, render: (_: unknown, r) => <span className="rr-truncate" style={{ display: 'block', maxWidth: 220 }} title={taskMap.get(r.task_id)?.title ?? r.task_id}>{taskMap.get(r.task_id)?.title ?? `任务 ${shortId(r.task_id)}`}</span> },
    { title: '组别', dataIndex: 'arm', key: 'arm', width: 130, render: (v: string) => <StatusBadge label={evaluationArmLabels[v] ?? v} tone={v === 'A' ? 'neutral' : v === 'B' ? 'info' : 'accent'} size="small" /> },
    { title: '重复', dataIndex: 'repeat_index', key: 'repeat', width: 62, render: (v: number) => <span className="mono">#{v + 1}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 84, render: (v: string) => <StatusBadge label={evaluationStatusLabels[v] ?? v} tone={v === 'completed' || v === 'graded' || v === 'success' ? 'success' : v === 'failed' || v === 'error' ? 'error' : v === 'running' ? 'accent' : 'neutral'} size="small" /> },
    { title: '模型', dataIndex: 'model', key: 'model', width: 120, render: (v: string | null) => <span className="rr-truncate" style={{ display: 'block', maxWidth: 110 }} title={v ?? ''}>{v || '—'}</span> },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration', width: 84, render: (v: number) => formatDurationMs(v) },
    { title: 'Tokens', dataIndex: 'tokens', key: 'tokens', width: 84, render: (v: number) => formatNumber(v ?? 0) },
    { title: '分数', dataIndex: 'score', key: 'score', width: 82, render: (v: unknown) => <strong>{renderScore(v)}</strong> },
    { title: '时间', dataIndex: 'created_at', key: 'created', width: 134, render: (v: string | null) => <span className="rr-muted">{formatDateTime(v)}</span> },
  ];

  return (
    <div className="rr-page">
      <PageHeader
        level={2}
        title="评测与验证"
        subtitle="管理评测任务与运行记录，查看 A/B/C 对照结果；低频评测工具已从项目一级导航迁移至此。"
        back
        backTo={`/projects/${projectId}/settings/evaluation`}
        backLabel="返回项目设置"
        actions={
          <>
            <Segmented ariaLabel="评测视图" value={tab} onChange={(next) => updateParams({ tab: next === 'tasks' ? null : next, page: null })} options={[{ value: 'tasks', label: `评测任务 ${tasks.length}` }, { value: 'runs', label: '运行记录' }]} />
            {canManage && <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void tasksQuery.refetch(); void runsQuery.refetch(); void reportQuery.refetch(); }}>刷新</Button>}
          </>
        }
      />

      {!canManage && <div className="rr-banner info">当前角色仅可查看开发集评测任务与运行记录；保留集、新建、编辑、锁定与导入导出仅项目管理员（canManage）可用。</div>}

      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 340 }}>
            <Search size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input className="knowledge-input" style={{ width: '100%', paddingLeft: 30 }} placeholder={tab === 'tasks' ? '搜索任务标题、标识或提示词…' : '搜索任务标题、模型或组别…'} value={searchInput} onChange={(e) => setSearchInput(e.target.value)} aria-label="搜索评测" />
          </div>
          {tab === 'tasks' ? (
            <>
              <select className="knowledge-select" value={category} onChange={(e) => updateParams({ category: e.target.value, page: null })} aria-label="按类别筛选">
                <option value="">全部类别</option>
                {categories.map((c) => <option key={c} value={c}>{taskCategoryLabel(c)}</option>)}
              </select>
              <select className="knowledge-select" value={taskStatus} onChange={(e) => updateParams({ status: e.target.value, page: null })} aria-label="按状态筛选">
                <option value="">全部状态</option><option value="draft">草稿</option><option value="reviewed">已复核</option><option value="locked">已锁定</option>
              </select>
              {canManage && (
                <span title="保留集仅管理员与 PM 可见">
                  <Checkbox checked={includeHoldout} onChange={(e) => updateParams({ holdout: e.target.checked ? '1' : null, page: null })}>包含保留集</Checkbox>
                </span>
              )}
            </>
          ) : (
            <>
              <select className="knowledge-select" value={arm} onChange={(e) => updateParams({ arm: e.target.value, page: null })} aria-label="按组别筛选">
                <option value="">全部组别</option><option value="A">A 组（对照）</option><option value="B">B 组（上下文增强）</option><option value="C">C 组（完整能力）</option>
              </select>
              <select className="knowledge-select" style={{ maxWidth: 220 }} value={taskFilter} onChange={(e) => updateParams({ task: e.target.value, page: null })} aria-label="按任务筛选">
                <option value="">全部任务</option>
                {tasks.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
              </select>
            </>
          )}
          {(q || category || taskStatus || arm || taskFilter || (canManage && includeHoldout)) && (
            <Button variant="secondary" size="sm" onClick={() => { setSearchInput(''); const next = new URLSearchParams(); if (tab === 'runs') next.set('tab', 'runs'); setSearchParams(next, { replace: true }); }}>清除筛选</Button>
          )}
          <span className="rr-muted" style={{ marginLeft: 'auto' }}>{tab === 'tasks' ? `共 ${filteredTasks.length} 个任务` : `共 ${filteredRuns.length} / ${runs.length} 条运行`}</span>
        </div>
        {canManage && tab === 'tasks' && (
          <div className="rr-toolbar">
            <input ref={importInputRef} type="file" accept=".json,application/json" hidden onChange={(e) => void handleImport(e.target.files?.[0] ?? null)} />
            <Button variant="secondary" size="sm" icon={<FileUp size={13} />} loading={importing} onClick={() => importInputRef.current?.click()}>导入评测包</Button>
            <Button variant="secondary" size="sm" icon={<Download size={13} />} onClick={() => void handleExport()}>导出评测包</Button>
            <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreate}>新建评测任务</Button>
          </div>
        )}
      </div>

      {tab === 'tasks' ? (
        <div className="rr-panel rr-panel--flush">
          {tasksQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div> : tasksQuery.isError ? (
            <ErrorState title="评测任务加载失败" description="暂时无法获取评测任务列表，请稍后重试。" onRetry={() => void tasksQuery.refetch()} />
          ) : filteredTasks.length === 0 ? (
            <EmptyState title={tasks.length === 0 ? '暂无评测任务' : '没有符合筛选条件的评测任务'} description={tasks.length === 0 ? (canManage ? '可新建评测任务或导入评测包。' : '项目尚未创建评测任务。') : '可清除筛选查看全部任务。'} actions={canManage && tasks.length === 0 ? <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreate}>新建评测任务</Button> : undefined} />
          ) : (
            <Table<EvaluationTask> dataSource={taskPageItems} columns={taskColumns} rowKey="id" size="small" scroll={{ x: 870 }} pagination={{ pageSize: taskPageSize, current: Math.min(page, taskPages), total: filteredTasks.length, showSizeChanger: false, onChange: (p) => updateParams({ page: p > 1 ? String(p) : null }), showTotal: (t) => `共 ${t} 个任务` }} />
          )}
        </div>
      ) : (
        <>
          <ReportOverview report={reportQuery.data} loading={reportQuery.isLoading} error={reportQuery.isError} onRetry={() => void reportQuery.refetch()} />
          <div className="rr-panel rr-panel--flush">
            {runsQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div> : runsQuery.isError ? (
              <ErrorState title="运行记录加载失败" description="暂时无法获取评测运行记录，请稍后重试。" onRetry={() => void runsQuery.refetch()} />
            ) : filteredRuns.length === 0 ? (
              <EmptyState title={runs.length === 0 ? '暂无运行记录' : '没有符合筛选条件的运行记录'} description="运行评测任务后，分数、耗时与组别对照会显示在这里。" />
            ) : (
              <Table<EvaluationRun> dataSource={runPageItems} columns={runColumns} rowKey="id" size="small" scroll={{ x: 1120 }} pagination={{ pageSize: runPageSize, current: runPage, total: filteredRuns.length, showSizeChanger: false, onChange: (p) => updateParams({ page: p > 1 ? String(p) : null }), showTotal: (t) => `共 ${t} 条运行记录` }} />
            )}
          </div>
        </>
      )}

      <Modal open={modalOpen} title={editing ? '编辑评测任务' : '新建评测任务'} okText="保存任务" cancelText="取消" confirmLoading={saveMutation.isPending} onCancel={() => setModalOpen(false)} onOk={() => { if (validateForm()) saveMutation.mutate(); }} width={720}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, maxHeight: '68vh', overflowY: 'auto', paddingRight: 4 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <FormField label="任务标识" required error={formErrors.task_key} htmlFor="eval-key"><input id="eval-key" className="knowledge-input mono" value={form.task_key} onChange={(e) => setForm((f) => ({ ...f, task_key: e.target.value }))} /></FormField>
            <FormField label="类别" htmlFor="eval-category">
              <select id="eval-category" className="knowledge-select" style={{ width: '100%' }} value={form.category} onChange={(e) => setForm((f) => ({ ...f, category: e.target.value }))}>{categories.map((c) => <option key={c} value={c}>{taskCategoryLabel(c)}</option>)}</select>
            </FormField>
          </div>
          <FormField label="标题" required error={formErrors.title} htmlFor="eval-title"><input id="eval-title" className="knowledge-input" value={form.title} onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))} /></FormField>
          <FormField label="评测提示词" required error={formErrors.prompt} htmlFor="eval-prompt"><textarea id="eval-prompt" className="knowledge-input" style={{ height: 84, padding: '8px 10px' }} value={form.prompt} onChange={(e) => setForm((f) => ({ ...f, prompt: e.target.value }))} /></FormField>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
            <FormField label="难度" htmlFor="eval-difficulty"><select id="eval-difficulty" className="knowledge-select" style={{ width: '100%' }} value={form.difficulty} onChange={(e) => setForm((f) => ({ ...f, difficulty: e.target.value }))}><option value="easy">简单</option><option value="medium">中等</option><option value="hard">困难</option></select></FormField>
            <FormField label="数据集" htmlFor="eval-split"><select id="eval-split" className="knowledge-select" style={{ width: '100%' }} value={form.split} onChange={(e) => setForm((f) => ({ ...f, split: e.target.value as 'dev' | 'holdout' }))}><option value="dev">开发集</option><option value="holdout">保留集</option></select></FormField>
            <FormField label="状态" htmlFor="eval-status"><select id="eval-status" className="knowledge-select" style={{ width: '100%' }} value={form.status} onChange={(e) => setForm((f) => ({ ...f, status: e.target.value as 'draft' | 'reviewed' | 'locked' }))}><option value="draft">草稿</option><option value="reviewed">已复核</option></select></FormField>
          </div>
          <FormField label="仓库范围" help="逗号分隔，留空表示项目全部仓库" htmlFor="eval-repo"><input id="eval-repo" className="knowledge-input" value={form.repo_scope} onChange={(e) => setForm((f) => ({ ...f, repo_scope: e.target.value }))} /></FormField>
          <FormField label="金标条目（JSON 数组）" help='如 [{"item_id":"G1","statement":"必须识别医保限价规则"}]' htmlFor="eval-gold"><textarea id="eval-gold" className="knowledge-input mono" style={{ height: 90, padding: '8px 10px' }} value={form.gold_items} onChange={(e) => setForm((f) => ({ ...f, gold_items: e.target.value }))} /></FormField>
          <FormField label="评分标准 Rubric（JSON 对象）" htmlFor="eval-rubric"><textarea id="eval-rubric" className="knowledge-input mono" style={{ height: 80, padding: '8px 10px' }} value={form.rubric} onChange={(e) => setForm((f) => ({ ...f, rubric: e.target.value }))} /></FormField>
          <FormField label="排除项" help="逗号分隔" htmlFor="eval-exclude"><input id="eval-exclude" className="knowledge-input" value={form.exclusion_list} onChange={(e) => setForm((f) => ({ ...f, exclusion_list: e.target.value }))} /></FormField>
        </div>
      </Modal>

      <ConfirmDialog open={!!lockTarget} title={`锁定评测任务「${lockTarget?.title ?? ''}」？`} description="锁定后该任务不可再编辑；如需调整需重新导入评测包或创建新任务。" impact="锁定操作不可在界面撤销。" confirmText="确认锁定" loading={lockMutation.isPending} onCancel={() => setLockTarget(null)} onConfirm={() => { if (lockTarget) lockMutation.mutate(lockTarget.id); }} />
    </div>
  );
}

function ReportOverview({ report, loading, error, onRetry }: { report?: EvaluationReport; loading: boolean; error: boolean; onRetry: () => void }) {
  if (loading) return <div className="rr-panel"><Skeleton rows={3} /></div>;
  if (error) return <div className="rr-panel"><ErrorState compact title="评测概览加载失败" onRetry={onRetry} /></div>;
  if (!report) return null;
  const arms = (['A', 'B', 'C'] as const).map((key) => ({ key, data: report.arms?.[key] }));
  return (
    <div className="rr-three-col">
      {arms.map(({ key, data }) => {
        const metricEntries = Object.entries(data?.metrics ?? {}).filter(([, v]) => typeof v === 'number').slice(0, 3);
        return (
          <div key={key} className="rr-panel">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <h3 className="rr-card-title">{evaluationArmLabels[key]}</h3>
              <StatusBadge label={`${data?.runs ?? 0} 次运行`} tone={key === 'A' ? 'neutral' : key === 'B' ? 'info' : 'accent'} size="small" />
            </div>
            <div className="rr-muted" style={{ marginTop: 4 }}>覆盖 {data?.tasks ?? 0} 个任务 · 平均 {formatDurationMs(data?.avg_duration_ms)} · {formatNumber(Math.round(data?.avg_tokens ?? 0))} tokens</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
              {metricEntries.length === 0 ? <span className="rr-muted">暂无评分指标</span> : metricEntries.map(([metric, value]) => (
                <StatusBadge key={metric} label={`${METRIC_LABELS[metric] ?? '指标'} ${formatScorePercent(value)}`} tone="neutral" size="small" />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
