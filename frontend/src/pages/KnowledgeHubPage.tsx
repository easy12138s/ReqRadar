import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import { BookOpen, ArrowRight, FolderKanban } from 'lucide-react';
import { listProjects } from '@/api/projects';
import { getRecentKnowledge } from '@/api/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { formatTimeAgo, formatNumber } from '@/utils/format';

/**
 * 知识库入口页
 * 路由：/knowledge
 * 展示可选项目及知识条目数量，点击进入项目知识库 (/knowledge/:projectId)
 */
export default function KnowledgeHubPage() {
  const navigate = useNavigate();
  const { data: projectsData, isLoading } = useQuery({
    queryKey: ['projects', 'knowledge-hub'],
    queryFn: () => listProjects({ limit: 100 }),
  });
  const { data: recent } = useQuery({
    queryKey: ['knowledge', 'recent', 'hub'],
    queryFn: () => getRecentKnowledge(8),
  });

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const projects = projectsData?.items ?? [];
  const stats = projectsData?.stats ?? {};

  return (
    <div>
      <PageHeader title="知识库" subtitle="选择项目查看其长期知识条目（knowledge-service）" />

      {projects.length === 0 ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description="暂无项目，请先创建项目">
            <Button variant="primary" onClick={() => navigate('/projects')}>前往项目管理</Button>
          </Empty>
        </div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: '16px', marginBottom: '24px' }}>
          {projects.map((project) => {
            const projectStats = stats[project.id];
            return (
              <div
                key={project.id}
                onClick={() => navigate(`/knowledge/${project.id}`)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') navigate(`/knowledge/${project.id}`);
                }}
                style={{
                  background: 'var(--color-surface)',
                  border: '1px solid var(--color-border)',
                  borderRadius: 'var(--radius-md)',
                  padding: '18px',
                  cursor: 'pointer',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '10px',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <FolderKanban size={16} style={{ color: 'var(--color-text-secondary)' }} />
                  <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
                    {project.name}
                  </span>
                </div>
                <p style={{ margin: 0, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', minHeight: '18px' }}>
                  {project.description || '暂无描述'}
                </p>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 'auto' }}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                    <BookOpen size={13} />
                    {formatNumber(projectStats?.knowledge_count ?? 0)} 条知识
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: 'var(--text-xs)', color: 'var(--rr-accent)', fontWeight: 500 }}>
                    进入知识库 <ArrowRight size={13} />
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '20px' }}>
        <h2 style={{ margin: '0 0 12px', fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
          最近更新
        </h2>
        {!recent || recent.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>暂无知识更新记录</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {recent.map((item) => (
              <div key={item.id} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', fontSize: 'var(--text-sm)' }}>
                <span style={{ color: 'var(--color-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {String(item.payload?.title ?? item.payload?.name ?? item.payload?.topic ?? item.knowledge_type)}
                </span>
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', flexShrink: 0 }}>
                  {formatTimeAgo(item.updated_at)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
