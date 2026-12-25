import { useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Input, Modal, Select, Spin, message } from 'antd';
import { getCognition } from '@/api/cognition';
import {
  cancelCognitionBuildTask,
  createCognitionBuildTask,
  createProjectSource,
  deleteProjectSource,
  indexProject,
  listCognitionBuildTasks,
  listProjectSources,
  scanProjectProfile,
} from '@/api/projects';
import type { CognitionBuildTask, ProjectSourceCreateRequest } from '@/api/projects';
import Button from '@/components/ui/Button';
import TaskFeedback from '@/components/ui/TaskFeedback';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import type { TaskFamily } from '@/utils/taskFeedback';

interface SourcesTaskFeedback {
  family: TaskFamily;
  status: string;
  title: string;
  message?: string;
  startedAt?: string;
  finishedAt?: string;
}

const taskStatusLabel: Record<string, string> = {
  pending: '排队中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

const stepStatusLabel: Record<string, string> = {
  pending: '等待',
  running: '执行中',
  succeeded: '完成',
  failed: '失败',
  skipped: '跳过',
  cancelled: '已取消',
};

const emptySourceForm: ProjectSourceCreateRequest = {
  source_key: '',
  source_type: 'git',
  location: '',
  branch: '',
  pinned_commit: '',
  exclude_patterns: [],
  index_git: true,
  is_active: true,
};

export default function ProjectSourcesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [taskFeedback, setTaskFeedback] = useState<SourcesTaskFeedback | null>(null);
  const [form, setForm] = useState<ProjectSourceCreateRequest>(emptySourceForm);
  const [excludeText, setExcludeText] = useState('');
  const [showForm, setShowForm] = useState(false);
  const scanStartedAtRef = useRef<string>('');
  const indexStartedAtRef = useRef<string>('');
  const now = () => new Date().toLocaleTimeString('zh-CN');

  const { data: cognition, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });
  const sourcesQuery = useQuery({
    queryKey: ['project-sources', projectId],
    queryFn: () => listProjectSources(projectId!),
    enabled: !!projectId,
  });
  const tasksQuery = useQuery({
    queryKey: ['cognition-build-tasks', projectId],
    queryFn: () => listCognitionBuildTasks(projectId!, { limit: 10 }),
    enabled: !!projectId,
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((t) => t.status === 'pending' || t.status === 'running') ? 3000 : false;
    },
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['project-sources', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['cognition-build-tasks', projectId] });
  };

  const scanMutation = useMutation({
    mutationFn: () => scanProjectProfile(projectId!),
    onMutate: () => {
      scanStartedAtRef.current = now();
      setTaskFeedback({ family: 'profile_scan', status: 'running', title: '扫描项目画像', startedAt: scanStartedAtRef.current });
    },
    onSuccess: (res) => {
      setTaskFeedback({
        family: 'profile_scan',
        status: res.warnings?.length ? 'warning' : 'success',
        title: '扫描项目画像',
        message: res.warnings?.length ? `扫描完成，提示：${res.warnings.join('；')}` : '扫描完成',
        startedAt: scanStartedAtRef.current,
        finishedAt: now(),
      });
      invalidate();
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
    },
    onError: () => {
      setTaskFeedback({ family: 'profile_scan', status: 'error', title: '扫描项目画像', message: '扫描项目画像失败', startedAt: scanStartedAtRef.current, finishedAt: now() });
      message.error('扫描项目画像失败');
    },
  });

  const legacyIndexMutation = useMutation({
    mutationFn: () => indexProject(projectId!),
    onMutate: () => {
      indexStartedAtRef.current = now();
      setTaskFeedback({ family: 'index', status: 'running', title: '代码索引', startedAt: indexStartedAtRef.current });
    },
    onSuccess: (res) => {
      setTaskFeedback({
        family: 'index',
        status: res.status,
        title: '代码索引',
        message: res.errors?.length ? `索引${res.status === 'ready' ? '完成' : res.status}：${res.errors[0]}` : `索引${res.status === 'ready' ? '完成' : res.status}`,
        startedAt: indexStartedAtRef.current,
        finishedAt: now(),
      });
      invalidate();
    },
    onError: () => {
      setTaskFeedback({ family: 'index', status: 'error', title: '代码索引', message: '触发索引失败', startedAt: indexStartedAtRef.current, finishedAt: now() });
      message.error('触发索引失败');
    },
  });

  const createSourceMutation = useMutation({
    mutationFn: () => {
      const exclude = excludeText
        .split(/\r?\n|,/)
        .map((item) => item.trim())
        .filter(Boolean);
      return createProjectSource(projectId!, {
        ...form,
        source_key: form.source_key.trim(),
        location: (form.location ?? '').trim(),
        branch: (form.branch ?? '').trim() || null,
        pinned_commit: (form.pinned_commit ?? '').trim() || null,
        exclude_patterns: exclude,
      });
    },
    onSuccess: () => {
      message.success('数据源已添加');
      setForm(emptySourceForm);
      setExcludeText('');
      setShowForm(false);
      invalidate();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '添加数据源失败');
    },
  });

  const deleteSourceMutation = useMutation({
    mutationFn: (sourceId: string) => deleteProjectSource(projectId!, sourceId),
    onSuccess: () => {
      message.success('数据源已移除');
      invalidate();
    },
    onError: () => message.error('移除数据源失败'),
  });

  const buildMutation = useMutation({
    mutationFn: () => createCognitionBuildTask(projectId!, { trigger: 'manual' }),
    onSuccess: (task) => {
      message.success('认知构建任务已创建');
      setTaskFeedback({
        family: 'index',
        status: 'running',
        title: '认知构建',
        message: `任务 ${task.task_id.slice(0, 8)} 已进入队列`,
        startedAt: now(),
      });
      invalidate();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '创建认知构建任务失败');
    },
  });

  const cancelTaskMutation = useMutation({
    mutationFn: (taskId: string) => cancelCognitionBuildTask(projectId!, taskId),
    onSuccess: () => {
      message.success('任务已取消');
      invalidate();
    },
    onError: () => message.error('取消失败'),
  });

  if (isLoading) return <Spin />;
  const sources = sourcesQuery.data?.items ?? [];
  const tasks = tasksQuery.data?.items ?? [];
  const hasRunningTask = tasks.some((t) => t.status === 'pending' || t.status === 'running');
  const legacySourceType = cognition?.project.source_type;

  const handleDelete = (source: { id: string; source_key: string }) => {
    Modal.confirm({
      title: `移除数据源 ${source.source_key}？`,
      content: '移除后该仓库产生的代码索引、依赖、关联与提交记录会标记为过期，不再作为当前事实参与影响分析。',
      okText: '移除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: () => deleteSourceMutation.mutateAsync(source.id),
    });
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
        <div>
          <h2 style={{ margin: 0 }}>数据源与认知构建</h2>
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 4 }}>
            支持多仓库固定 commit 索引，Git 即版本真相源；构建会依次执行代码索引、依赖提取、Git 历史、需求关联与治理重算。
          </div>
        </div>
        {capabilities.canManage && (
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <Button variant="ghost" size="small" onClick={() => setShowForm((v) => !v)}>
              {showForm ? '收起新增' : '新增数据源'}
            </Button>
            <Button
              variant="ghost"
              size="small"
              disabled={scanMutation.isPending || legacyIndexMutation.isPending}
              onClick={() => scanMutation.mutate()}
            >
              {scanMutation.isPending ? '扫描中...' : '重新扫描画像'}
            </Button>
            {sources.length > 0 ? (
              <Button
                variant="accent"
                size="small"
                disabled={buildMutation.isPending || hasRunningTask}
                onClick={() => buildMutation.mutate()}
              >
                {hasRunningTask ? '构建中...' : buildMutation.isPending ? '创建中...' : '启动认知构建'}
              </Button>
            ) : (
              (legacySourceType === 'git' || legacySourceType === 'local' || legacySourceType === 'upload') && (
                <Button
                  variant="accent"
                  size="small"
                  disabled={legacyIndexMutation.isPending || scanMutation.isPending}
                  onClick={() => legacyIndexMutation.mutate()}
                >
                  {legacyIndexMutation.isPending ? '索引中...' : '触发代码索引'}
                </Button>
              )
            )}
          </div>
        )}
      </div>

      {taskFeedback && (
        <TaskFeedback
          family={taskFeedback.family}
          status={taskFeedback.status}
          title={taskFeedback.title}
          message={taskFeedback.message}
          startedAt={taskFeedback.startedAt}
          finishedAt={taskFeedback.finishedAt}
        />
      )}

      {showForm && capabilities.canManage && (
        <div style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: 12, display: 'grid', gap: 10 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              数据源键（路径前缀）
              <Input
                size="small"
                placeholder="如 his-back-outpatient-service"
                value={form.source_key}
                onChange={(e) => setForm({ ...form, source_key: e.target.value })}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              类型
              <Select
                size="small"
                value={form.source_type}
                onChange={(value) => setForm({ ...form, source_type: value })}
                options={[
                  { value: 'git', label: 'Git 仓库' },
                  { value: 'local', label: '本地目录（受允许根目录约束）' },
                  { value: 'upload', label: '项目上传目录' },
                ]}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              仓库地址 / 本地路径
              <Input
                size="small"
                placeholder="Git URL 或运行时允许根目录下的路径"
                value={form.location}
                onChange={(e) => setForm({ ...form, location: e.target.value })}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              分支
              <Input
                size="small"
                placeholder="可填分支名，配合固定 commit 使用"
                value={form.branch ?? ''}
                onChange={(e) => setForm({ ...form, branch: e.target.value })}
              />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              固定 commit SHA
              <Input
                size="small"
                placeholder="推荐填写固定 commit"
                value={form.pinned_commit ?? ''}
                onChange={(e) => setForm({ ...form, pinned_commit: e.target.value })}
              />
            </label>
          </div>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            排除 glob（每行或逗号分隔）
            <Input.TextArea
              rows={2}
              placeholder="**/migrations/**, **/__pycache__/**"
              value={excludeText}
              onChange={(e) => setExcludeText(e.target.value)}
            />
          </label>
          <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
            <Checkbox
              checked={form.index_git ?? true}
              onChange={(e) => setForm({ ...form, index_git: e.target.checked })}
            >
              摄取 Git 历史
            </Checkbox>
            <Button
              variant="accent"
              size="small"
              disabled={!form.source_key.trim() || !(form.location ?? '').trim() || createSourceMutation.isPending}
              onClick={() => createSourceMutation.mutate()}
            >
              {createSourceMutation.isPending ? '保存中...' : '保存数据源'}
            </Button>
          </div>
        </div>
      )}

      <section>
        <h3 style={{ margin: '0 0 8px 0', fontSize: 14 }}>已配置数据源（{sources.length}）</h3>
        {sources.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>
            {capabilities.canManage
              ? '尚未配置多仓库数据源。点击“新增数据源”配置固定 commit 的仓库后，再启动认知构建。'
              : '项目尚未配置多仓库数据源。'}
          </div>
        ) : (
          <div style={{ display: 'grid', gap: 8 }}>
            {sources.map((src) => (
              <div key={src.id} style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <div>
                    <strong>{src.source_key}</strong> · {src.source_type}
                    {!src.is_active && <span style={{ marginLeft: 8, color: 'var(--color-text-tertiary)' }}>（停用）</span>}
                  </div>
                  {capabilities.canManage && (
                    <Button
                      variant="ghost"
                      size="small"
                      disabled={deleteSourceMutation.isPending}
                      onClick={() => handleDelete(src)}
                    >
                      移除
                    </Button>
                  )}
                </div>
                <div style={{ fontSize: 12, color: 'var(--color-text-secondary)', marginTop: 4, wordBreak: 'break-all' }}>
                  location: {src.location ?? '—'}
                </div>
                <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 2 }}>
                  branch: {src.branch ?? '—'} · pinned: {src.pinned_commit ?? '—'} · last indexed: {src.last_indexed_commit ?? '—'}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h3 style={{ margin: '0 0 8px 0', fontSize: 14 }}>最近认知构建任务</h3>
        {tasks.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无构建任务</div>
        ) : (
          <div style={{ display: 'grid', gap: 8 }}>
            {tasks.map((task: CognitionBuildTask) => (
              <div key={task.task_id} style={{ border: '1px solid var(--color-border)', borderRadius: 8, padding: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <div style={{ fontSize: 13 }}>
                    <strong>{taskStatusLabel[task.status] ?? task.status}</strong>
                    <span style={{ marginLeft: 8, color: 'var(--color-text-tertiary)', fontSize: 12 }}>
                      {task.task_id.slice(0, 8)} · {task.trigger} · {task.started_at ?? task.created_at ?? '—'}
                    </span>
                  </div>
                  {capabilities.canManage && (task.status === 'pending' || task.status === 'running') && (
                    <Button
                      variant="ghost"
                      size="small"
                      disabled={cancelTaskMutation.isPending}
                      onClick={() => cancelTaskMutation.mutate(task.task_id)}
                    >
                      取消
                    </Button>
                  )}
                </div>
                {task.error && (
                  <div style={{ fontSize: 12, color: 'var(--state-error)', marginTop: 4 }}>{task.error}</div>
                )}
                {task.warnings?.length > 0 && (
                  <div style={{ fontSize: 12, color: 'var(--state-warning)', marginTop: 4 }}>
                    提示：{task.warnings.slice(0, 3).join('；')}
                  </div>
                )}
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                  {task.steps.map((step) => (
                    <span
                      key={step.step_key}
                      title={step.error ?? ''}
                      style={{
                        fontSize: 11,
                        padding: '1px 8px',
                        borderRadius: 9999,
                        border: '1px solid var(--color-border)',
                        color:
                          step.status === 'failed'
                            ? 'var(--state-error)'
                            : step.status === 'succeeded'
                              ? 'var(--state-success)'
                              : 'var(--color-text-secondary)',
                      }}
                    >
                      {step.step_key} · {stepStatusLabel[step.status] ?? step.status}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
