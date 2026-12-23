import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Tag } from 'antd';
import { getCognition } from '@/api/cognition';
import PageHeader from '@/components/ui/PageHeader';

const STATUS_COLOR: Record<string, string> = {
  ready: 'green',
  partial: 'gold',
  empty: 'default',
  stale: 'orange',
  conflict: 'red',
};

export default function ProjectOverviewPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });

  if (isLoading) {
    return <div style={{ display: 'flex', justifyContent: 'center', padding: '40px' }}><Spin /></div>;
  }
  if (!data) return null;
  const project = data.project;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <PageHeader title={project.name} subtitle={project.description ?? undefined} />
      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>认知状态</h2>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '10px' }}>
          {data.dimensions.map((dim) => (
            <Link
              key={dim.key}
              to={`/projects/${projectId}/cognition/profile#${dim.key}`}
              style={{ ...cardStyle, textDecoration: 'none', padding: '12px' }}
            >
              <div style={{ fontWeight: 600, fontSize: '13px' }}>{dim.label}</div>
              <div style={{ marginTop: '6px' }}>
                <Tag color={STATUS_COLOR[dim.status] ?? 'default'}>{dim.status}</Tag>
                <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
                  {dim.item_count} 条
                </span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>需要关注</h2>
        {data.attention.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无需要关注的问题</p>
        ) : (
          <ul style={{ margin: 0, paddingLeft: '18px' }}>
            {data.attention.map((item) => (
              <li key={item.kind} style={{ marginBottom: '6px' }}>
                {item.message}
                {item.action && (
                  <Link to={item.action.route} style={{ marginLeft: '8px', color: '#7C3AED' }}>
                    {item.action.label}
                  </Link>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>近期变化</h2>
        {data.recent_activity.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无近期活动</p>
        ) : (
          <ul style={{ margin: 0, paddingLeft: '18px' }}>
            {data.recent_activity.map((item, idx) => (
              <li key={`${item.kind}-${idx}`} style={{ marginBottom: '6px' }}>
                {item.title} {item.at ? `· ${item.at}` : ''}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: '8px',
  padding: '16px',
};
const sectionTitleStyle: React.CSSProperties = { margin: '0 0 10px', fontSize: '15px' };
