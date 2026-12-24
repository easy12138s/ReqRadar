import { useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Spin, message } from 'antd';
import { getCognition } from '@/api/cognition';
import { indexProject, scanProjectProfile } from '@/api/projects';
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

export default function ProjectSourcesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [taskFeedback, setTaskFeedback] = useState<SourcesTaskFeedback | null>(null);
  const scanStartedAtRef = useRef<string>('');
  const indexStartedAtRef = useRef<string>('');

  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });

  const now = () => new Date().toLocaleTimeString('zh-CN');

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
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
    },
    onError: () => {
      setTaskFeedback({ family: 'profile_scan', status: 'error', title: '扫描项目画像', message: '扫描项目画像失败', startedAt: scanStartedAtRef.current, finishedAt: now() });
      message.error('扫描项目画像失败');
    },
  });

  const indexMutation = useMutation({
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
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: () => {
      setTaskFeedback({ family: 'index', status: 'error', title: '代码索引', message: '触发索引失败', startedAt: indexStartedAtRef.current, finishedAt: now() });
      message.error('触发索引失败');
    },
  });

  if (isLoading) return <Spin />;
  const sourceType = data?.project.source_type;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
        <h2 style={{ margin: 0 }}>数据源与索引状态</h2>
        {capabilities.canManage && (
          <div style={{ display: 'flex', gap: '8px' }}>
            <Button
              variant="ghost"
              size="small"
              disabled={scanMutation.isPending || indexMutation.isPending}
              onClick={() => scanMutation.mutate()}
            >
              {scanMutation.isPending ? '扫描中...' : '重新扫描画像'}
            </Button>
            {(sourceType === 'git' || sourceType === 'local' || sourceType === 'upload') && (
              <Button
                variant="accent"
                size="small"
                disabled={indexMutation.isPending || scanMutation.isPending}
                onClick={() => indexMutation.mutate()}
              >
                {indexMutation.isPending ? '索引中...' : '触发代码索引'}
              </Button>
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
      {(data?.sources ?? []).map((src) => (
        <div key={src.source_id} style={{ border: '1px solid var(--color-border)', borderRadius: '8px', padding: '12px' }}>
          <div><strong>{src.kind}</strong> · {src.source_id}</div>
          <div>revision: {src.revision ?? '—'}</div>
          <div>index_status: {src.index_status}</div>
          <div>indexed_at: {src.indexed_at ?? '—'}</div>
        </div>
      ))}
    </div>
  );
}
