import { useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Spin, message } from 'antd';
import { getCognition } from '@/api/cognition';
import { indexProject, scanProjectProfile } from '@/api/projects';
import Button from '@/components/ui/Button';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

export default function ProjectSourcesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [messageText, setMessageText] = useState('');

  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });

  const scanMutation = useMutation({
    mutationFn: () => scanProjectProfile(projectId!),
    onSuccess: (res) => {
      setMessageText(res.warnings?.length ? `扫描完成，提示：${res.warnings.join('；')}` : '扫描完成');
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
    },
    onError: () => message.error('扫描项目画像失败'),
  });

  const indexMutation = useMutation({
    mutationFn: () => indexProject(projectId!),
    onSuccess: (res) => {
      setMessageText(`索引${res.status === 'ready' ? '完成' : res.status}${res.errors?.length ? `：${res.errors[0]}` : ''}`);
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: () => message.error('触发索引失败'),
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
              disabled={scanMutation.isPending}
              onClick={() => scanMutation.mutate()}
            >
              {scanMutation.isPending ? '扫描中...' : '重新扫描画像'}
            </Button>
            {(sourceType === 'git' || sourceType === 'local' || sourceType === 'upload') && (
              <Button
                variant="accent"
                size="small"
                disabled={indexMutation.isPending}
                onClick={() => indexMutation.mutate()}
              >
                {indexMutation.isPending ? '索引中...' : '触发代码索引'}
              </Button>
            )}
          </div>
        )}
      </div>
      {messageText && <div style={{ fontSize: '12px' }}>{messageText}</div>}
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
