import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Input, Modal, Select, Spin, message } from 'antd';
import {
  createEvaluationTask,
  exportEvaluationPack,
  getEvaluationReport,
  importEvaluationPack,
  listEvaluationRuns,
  listEvaluationTasks,
  lockEvaluationTask,
  updateEvaluationTask,
} from '@/api/evaluation';
import type { EvaluationTask, EvaluationTaskInput } from '@/api/evaluation';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import Button from '@/components/ui/Button';

const categoryOptions = [
  { value: 'requirement_change', label: '需求变更 / 业务规则修改' },
  { value: 'bug_regression', label: 'Bug 修复 / 回归风险' },
  { value: 'cross_module', label: '跨模块 / 跨仓库影响' },
  { value: 'data_compat', label: '数据模型 / 字段 / 兼容性' },
  { value: 'refactor', label: '重构 / 架构 / 依赖' },
  { value: 'high_risk_rule', label: '高风险业务规则' },
];

const statusLabel: Record<string, string> = {
  draft: '草稿',
  reviewed: '已复核',
  locked: '已锁定',
};

const emptyForm = {
  task_key: '',
  category: 'requirement_change',
  title: '',
  prompt: '',
  difficulty: 'medium',
  split: 'dev' as 'dev' | 'holdout',
  goldJson: '[\n  {"layer": "direct_code", "severity": "critical", "statement": ""}\n]',
  rubricJson: '{"weights": {"critical": 1.0}}',
};

function parseJsonField(raw: string, label: string): unknown {
  const text = raw.trim();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`${label} 不是合法 JSON`);
  }
}

export default function EvaluationCenterPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const importInputRef = useRef<HTMLInputElement | null>(null);
  const [includeHoldout, setIncludeHoldout] = useState(false);
  const [includeHoldoutProject, setIncludeHoldoutProject] = useState(projectId);
  const [harnessVersion, setHarnessVersion] = useState('');
  const [harnessVersionProject, setHarnessVersionProject] = useState(projectId);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingTaskId, setEditingTaskId] = useState<string | null>(null);
  const [form, setForm] = useState(emptyForm);

  const effectiveIncludeHoldout =
    includeHoldout && includeHoldoutProject === projectId && capabilities.canManage;
  const activeHarnessVersion =
    harnessVersionProject === projectId ? harnessVersion : '';

  const tasksQuery = useQuery({
    queryKey: ['evaluation-tasks', projectId, effectiveIncludeHoldout],
    queryFn: () =>
      listEvaluationTasks(projectId, { include_holdout: effectiveIncludeHoldout }),
    enabled: !!projectId,
  });
  const runsQuery = useQuery({
    queryKey: ['evaluation-runs', projectId],
    queryFn: () => listEvaluationRuns(projectId, { limit: 500 }),
    enabled: !!projectId,
  });
  const reportQuery = useQuery({
    queryKey: ['evaluation-report', projectId, effectiveIncludeHoldout, activeHarnessVersion],
    queryFn: () =>
      getEvaluationReport(projectId, effectiveIncludeHoldout, activeHarnessVersion || undefined),
    enabled: !!projectId,
  });
  const runs = runsQuery.data?.items ?? [];
  const harnessVersions = useMemo(
    () =>
      Array.from(
        new Set(
          (reportQuery.data?.available_harness_versions ?? []).filter(
            (version): version is string => Boolean(version),
          ),
        ),
      ),
    [reportQuery.data?.available_harness_versions],
  );

  useEffect(() => {
    if (harnessVersionProject !== projectId) {
      setHarnessVersion('');
      setHarnessVersionProject(projectId);
    }
    if (includeHoldoutProject !== projectId) {
      setIncludeHoldout(false);
      setIncludeHoldoutProject(projectId);
    }
  }, [projectId, harnessVersionProject, includeHoldoutProject]);

  useEffect(() => {
    if (
      activeHarnessVersion &&
      reportQuery.data &&
      !harnessVersions.includes(activeHarnessVersion)
    ) {
      setHarnessVersion('');
    }
  }, [activeHarnessVersion, harnessVersions, reportQuery.data]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['evaluation-tasks', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['evaluation-runs', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['evaluation-report', projectId] });
  };

  const createMutation = useMutation({
    mutationFn: (payload: EvaluationTaskInput) =>
      editingTaskId
        ? updateEvaluationTask(projectId, editingTaskId, payload)
        : createEvaluationTask(projectId, payload),
    onSuccess: () => {
      message.success(editingTaskId ? '评测任务已更新' : '评测任务已创建');
      setModalOpen(false);
      setEditingTaskId(null);
      setForm(emptyForm);
      invalidate();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : editingTaskId ? '更新评测任务失败' : '创建评测任务失败');
    },
  });

  const importMutation = useMutation({
    mutationFn: (tasks: EvaluationTaskInput[]) => importEvaluationPack(projectId, tasks),
    onSuccess: (res) => {
      message.success(`评测任务包导入完成：新增 ${res.created}，更新 ${res.updated}，跳过 ${res.skipped}`);
      if (res.errors?.length) {
        message.warning(`有 ${res.errors.length} 条任务导入失败：${JSON.stringify(res.errors[0])}`);
      }
      invalidate();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '导入评测任务包失败');
    },
  });

  const lockMutation = useMutation({
    mutationFn: (taskId: string) => lockEvaluationTask(projectId, taskId),
    onSuccess: () => {
      message.success('评测任务已锁定');
      invalidate();
    },
    onError: () => message.error('锁定失败'),
  });

  const tasks = useMemo(() => tasksQuery.data?.items ?? [], [tasksQuery.data]);
  const report = reportQuery.data;
  const taskMap = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);

  const handleSave = () => {
    try {
      const goldRaw = parseJsonField(form.goldJson, '金标 JSON');
      const rubricRaw = parseJsonField(form.rubricJson, 'Rubric JSON');
      if (!form.task_key.trim() || !form.title.trim() || !form.prompt.trim()) {
        throw new Error('任务键、标题和题面不能为空');
      }
      if (goldRaw !== null && !Array.isArray(goldRaw)) {
        throw new Error('金标 JSON 必须是数组');
      }
      if (rubricRaw !== null && (typeof rubricRaw !== 'object' || Array.isArray(rubricRaw))) {
        throw new Error('Rubric JSON 必须是对象');
      }
      createMutation.mutate({
        task_key: form.task_key.trim(),
        category: form.category,
        title: form.title.trim(),
        prompt: form.prompt.trim(),
        difficulty: form.difficulty,
        split: form.split,
        gold_items: (goldRaw as Array<Record<string, unknown>>) ?? [],
        rubric: (rubricRaw as Record<string, unknown>) ?? {},
      });
    } catch (err) {
      message.error(err instanceof Error ? err.message : '表单内容不合法');
    }
  };

  const openEdit = (task: EvaluationTask) => {
    setEditingTaskId(task.id);
    setForm({
      task_key: task.task_key,
      category: task.category,
      title: task.title,
      prompt: task.prompt,
      difficulty: task.difficulty,
      split: task.split,
      goldJson: JSON.stringify(task.gold_items ?? [], null, 2),
      rubricJson: JSON.stringify(task.rubric ?? {}, null, 2),
    });
    setModalOpen(true);
  };

  const handleExport = async () => {
    try {
      const pack = await exportEvaluationPack(projectId, effectiveIncludeHoldout);
      const blob = new Blob([JSON.stringify(pack, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `evaluation-pack-${projectId}.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      message.error('导出评测任务包失败');
    }
  };

  const handleImportFile = async (file: File | null) => {
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const rawTasks = Array.isArray(parsed) ? parsed : parsed?.tasks;
      if (!Array.isArray(rawTasks)) {
        throw new Error('任务包 JSON 必须包含 tasks 数组');
      }
      importMutation.mutate(rawTasks as EvaluationTaskInput[]);
    } catch (err) {
      message.error(err instanceof Error ? err.message : '读取任务包失败');
    }
  };

  const handleLock = (task: EvaluationTask) => {
    Modal.confirm({
      title: `锁定评测任务 ${task.task_key}？`,
      content: '锁定后任务题面与金标不可再修改，仅用于评测运行。',
      okText: '锁定',
      cancelText: '取消',
      onOk: () => lockMutation.mutateAsync(task.id),
    });
  };

  if (tasksQuery.isLoading) return <Spin />;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <div>
          <h2 style={{ margin: 0 }}>评测中心</h2>
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 4 }}>
            评测任务与金标独立于项目知识库存储；A/B/C 运行记录与报告用于验证变更影响分析价值。
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <Checkbox
            checked={effectiveIncludeHoldout}
            disabled={!capabilities.canManage}
            onChange={(e) => {
              setIncludeHoldoutProject(projectId);
              setIncludeHoldout(e.target.checked);
            }}
          >
            包含 holdout（需管理权限）
          </Checkbox>
          {harnessVersions.length > 0 && (
            <Select
              size="small"
              style={{ minWidth: 190 }}
              value={activeHarnessVersion}
              onChange={(value) => setHarnessVersion(value)}
              options={[
                { value: '', label: '全部运行批次' },
                ...harnessVersions.map((version) => ({ value: version, label: version })),
              ]}
            />
          )}
          {capabilities.canManage && (
            <>
              <Button variant="ghost" size="small" onClick={() => void handleExport()}>
                导出任务包
              </Button>
              <input
                ref={importInputRef}
                type="file"
                accept=".json,application/json"
                style={{ display: 'none' }}
                onChange={(e) => {
                  void handleImportFile(e.target.files?.[0] ?? null);
                  e.target.value = '';
                }}
              />
              <Button
                variant="ghost"
                size="small"
                disabled={importMutation.isPending}
                onClick={() => importInputRef.current?.click()}
              >
                {importMutation.isPending ? '导入中...' : '导入任务包'}
              </Button>
              <Button
                variant="accent"
                size="small"
                onClick={() => {
                  setEditingTaskId(null);
                  setForm(emptyForm);
                  setModalOpen(true);
                }}
              >
                新建评测任务
              </Button>
            </>
          )}
        </div>
      </div>

      {(tasksQuery.isError || runsQuery.isError || reportQuery.isError) && (
        <div style={{ fontSize: 12, color: 'var(--state-error)' }}>
          评测数据加载失败（可能需要管理权限或服务不可用）
        </div>
      )}

      <section>
        <h3 style={{ margin: '0 0 8px 0', fontSize: 14 }}>评测任务（{tasks.length}）</h3>
        {tasks.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无评测任务</div>
        ) : (
          <div style={{ display: 'grid', gap: 8 }}>
            {tasks.map((task) => (
              <div key={task.id} style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <div>
                    <strong>{task.task_key}</strong> · {task.title}
                    <span style={{ marginLeft: 8, fontSize: 11, color: 'var(--color-text-tertiary)' }}>
                      {task.category} · {task.split} · v{task.gold_items?.length ?? 0} 金标
                    </span>
                  </div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <span
                      style={{
                        fontSize: 11,
                        padding: '1px 8px',
                        borderRadius: 9999,
                        border: '1px solid var(--color-border)',
                        color:
                          task.status === 'locked'
                            ? 'var(--state-success)'
                            : task.status === 'reviewed'
                              ? 'var(--state-warning)'
                              : 'var(--color-text-secondary)',
                      }}
                    >
                      {statusLabel[task.status] ?? task.status}
                    </span>
                    {capabilities.canManage && task.status !== 'locked' && (
                      <>
                        <Button variant="ghost" size="small" onClick={() => openEdit(task)}>
                          编辑
                        </Button>
                        <Button
                          variant="ghost"
                          size="small"
                          disabled={lockMutation.isPending}
                          onClick={() => handleLock(task)}
                        >
                          锁定
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                <div style={{ fontSize: 12, color: 'var(--color-text-secondary)', marginTop: 6, whiteSpace: 'pre-wrap' }}>
                  {task.prompt.length > 240 ? `${task.prompt.slice(0, 240)}...` : task.prompt}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h3 style={{ margin: '0 0 8px 0', fontSize: 14 }}>运行概览</h3>
        {report ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 8 }}>
            {(['A', 'B', 'C'] as const).map((arm) => (
              <div key={arm} style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: 12 }}>
                <div style={{ fontWeight: 600 }}>组 {arm}</div>
                <div style={{ fontSize: 12, color: 'var(--color-text-secondary)', marginTop: 4 }}>
                  runs: {report.arms[arm]?.runs ?? 0} · tasks: {report.arms[arm]?.tasks ?? 0} · avg tokens:{' '}
                  {report.arms[arm]?.avg_tokens ?? 0}
                </div>
                <div style={{ marginTop: 6, fontSize: 12 }}>
                  {Object.keys(report.arms[arm]?.metrics ?? {}).length === 0 ? (
                    <span style={{ color: 'var(--color-text-tertiary)' }}>暂无评分指标</span>
                  ) : (
                    Object.entries(report.arms[arm].metrics).map(([key, value]) => (
                      <div key={key}>
                        {key}: {value}
                      </div>
                    ))
                  )}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无报告</div>
        )}
      </section>

      <section>
        <h3 style={{ margin: '0 0 8px 0', fontSize: 14 }}>最近运行（{runs.length}）</h3>
        {runs.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无评测运行记录</div>
        ) : (
          <div style={{ overflowX: 'auto', border: '1px solid var(--color-border)', borderRadius: 8 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
              <thead>
                <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--color-border)' }}>
                  <th style={{ padding: 8 }}>任务</th>
                  <th style={{ padding: 8 }}>组别</th>
                  <th style={{ padding: 8 }}>状态</th>
                  <th style={{ padding: 8 }}>Tokens</th>
                  <th style={{ padding: 8 }}>耗时(ms)</th>
                  <th style={{ padding: 8 }}>评分</th>
                </tr>
              </thead>
              <tbody>
                {runs.slice(0, 50).map((run) => (
                  <tr key={run.id} style={{ borderBottom: '1px solid var(--color-divider)' }}>
                    <td style={{ padding: 8 }}>{taskMap.get(run.task_id)?.task_key ?? run.task_id.slice(0, 8)}</td>
                    <td style={{ padding: 8 }}>{run.arm}</td>
                    <td style={{ padding: 8 }}>{run.status}</td>
                    <td style={{ padding: 8 }}>{run.tokens}</td>
                    <td style={{ padding: 8 }}>{run.duration_ms}</td>
                    <td style={{ padding: 8 }}>{JSON.stringify(run.score)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Modal
        title={editingTaskId ? '编辑评测任务' : '新建评测任务'}
        open={modalOpen}
        onCancel={() => {
          setModalOpen(false);
          setEditingTaskId(null);
        }}
        onOk={handleSave}
        okText={editingTaskId ? '保存' : '创建'}
        cancelText="取消"
        confirmLoading={createMutation.isPending}
        width={720}
      >
        <div style={{ display: 'grid', gap: 10 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              任务键
              <Input
                size="small"
                placeholder="如 HIS-IMPACT-001"
                value={form.task_key}
                onChange={(e) => setForm({ ...form, task_key: e.target.value })}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              标题
              <Input
                size="small"
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              类别
              <Select
                size="small"
                value={form.category}
                onChange={(value) => setForm({ ...form, category: value })}
                options={categoryOptions}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              分组
              <Select
                size="small"
                value={form.split}
                onChange={(value) => setForm({ ...form, split: value })}
                options={[
                  { value: 'dev', label: 'dev' },
                  { value: 'holdout', label: 'holdout' },
                ]}
              />
            </label>
          </div>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            变更任务题面（不要包含 commit / 文件路径 / 符号名 / 需求编号）
            <Input.TextArea
              rows={4}
              value={form.prompt}
              onChange={(e) => setForm({ ...form, prompt: e.target.value })}
            />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            金标条目 JSON
            <Input.TextArea
              rows={4}
              value={form.goldJson}
              onChange={(e) => setForm({ ...form, goldJson: e.target.value })}
            />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            Rubric JSON
            <Input.TextArea
              rows={2}
              value={form.rubricJson}
              onChange={(e) => setForm({ ...form, rubricJson: e.target.value })}
            />
          </label>
        </div>
      </Modal>
    </div>
  );
}
