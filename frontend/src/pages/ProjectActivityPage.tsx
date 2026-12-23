import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import { getCognition } from '@/api/cognition';

export default function ProjectActivityPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });
  if (isLoading) return <Spin />;
  const activities = data?.recent_activity ?? [];
  return (
    <div>
      <h2>近期活动</h2>
      {activities.length === 0 ? (
        <Empty description="暂无活动记录" />
      ) : (
        <ul>
          {activities.map((a, idx) => (
            <li key={`${a.kind}-${idx}`}>{a.title} {a.at ? `· ${a.at}` : ''} {a.actor ? `· ${a.actor}` : ''}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
