import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin } from 'antd';
import { getCognition } from '@/api/cognition';

export default function ProjectSourcesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });
  if (isLoading) return <Spin />;
  return (
    <div>
      <h2>数据源与索引状态</h2>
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
