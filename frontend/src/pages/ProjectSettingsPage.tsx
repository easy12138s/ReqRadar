import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin } from 'antd';
import { getProject } from '@/api/projects';

export default function ProjectSettingsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data, isLoading } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });
  if (isLoading) return <Spin />;
  if (!data) return null;
  return (
    <div>
      <h2>项目设置</h2>
      <p>项目名称：{data.name}</p>
      <p>来源类型：{data.source_type ?? '—'}</p>
      <p>状态：{data.status}</p>
    </div>
  );
}
