import { NavLink, Outlet, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getProject } from '@/api/projects';

const NAV_ITEMS = [
  { to: '', label: '概览', end: true },
  { to: 'cognition/profile', label: '蓝图' },
  { to: 'cognition/modules', label: '模块' },
  { to: 'knowledge', label: '知识库' },
  { to: 'analysis', label: '分析会话' },
  { to: 'activity', label: '活动' },
  { to: 'sources', label: '数据源' },
  { to: 'settings', label: '设置' },
];

export default function ProjectWorkspaceShell() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });

  return (
    <div>
      <div style={{ marginBottom: '12px' }}>
        <h1 style={{ margin: 0, fontSize: '20px' }}>{project?.name ?? '项目工作空间'}</h1>
        {project?.description && (
          <p style={{ margin: '4px 0 0', color: 'var(--color-text-tertiary)', fontSize: '13px' }}>
            {project.description}
          </p>
        )}
      </div>
      <nav
        aria-label="项目导航"
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: '4px',
          borderBottom: '1px solid var(--color-border)',
          marginBottom: '16px',
          paddingBottom: '6px',
        }}
      >
        {NAV_ITEMS.map((item) => {
          const target = item.to
            ? `/projects/${projectId}/${item.to}`
            : `/projects/${projectId}`;
          return (
            <NavLink
              key={item.label}
              to={target}
              end={item.end}
              style={({ isActive }) => ({
                padding: '5px 10px',
                borderRadius: '6px',
                textDecoration: 'none',
                fontSize: '13px',
                color: isActive ? '#7C3AED' : 'var(--color-text-secondary)',
                background: isActive ? 'rgba(124,58,237,0.08)' : 'transparent',
                fontWeight: isActive ? 600 : 400,
              })}
            >
              {item.label}
            </NavLink>
          );
        })}
      </nav>
      <Outlet />
    </div>
  );
}
