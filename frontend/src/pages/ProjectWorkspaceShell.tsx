import { NavLink, Outlet, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Settings } from 'lucide-react';
import { getProject, listProjects } from '@/api/projects';

const NAV_ITEMS = [
  { to: '', label: '总览', end: true },
  { to: 'cognition', label: '认知' },
  { to: 'analysis', label: '分析' },
  { to: 'knowledge', label: '知识' },
  { to: 'sources', label: '数据源' },
  { to: 'evaluation', label: '评测' },
];

export default function ProjectWorkspaceShell() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });
  const { data: projectsData } = useQuery({
    queryKey: ['projects', 'workspace-switcher'],
    queryFn: () => listProjects({ limit: 100 }),
    staleTime: 60_000,
  });
  const projects = projectsData?.items ?? [];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16, marginBottom: 12 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <h1 style={{ margin: 0, fontSize: 20, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {project?.name ?? '项目工作空间'}
            </h1>
            <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)', flexShrink: 0 }}>当前项目</span>
          </div>
          {project?.description && (
            <p style={{ margin: '4px 0 0', color: 'var(--color-text-tertiary)', fontSize: 13 }}>
              {project.description}
            </p>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          <select
            aria-label="切换项目"
            value={projectId}
            onChange={(e) => navigate(`/projects/${e.target.value}`)}
            style={{
              height: 32,
              maxWidth: 220,
              padding: '0 8px',
              fontSize: 13,
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 6,
              color: 'var(--color-text-primary)',
            }}
          >
            {projects.length === 0 && projectId && (
              <option value={projectId}>{project?.name ?? projectId}</option>
            )}
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            title="项目设置"
            aria-label="项目设置"
            onClick={() => navigate(`/projects/${projectId}/settings`)}
            style={{
              width: 32,
              height: 32,
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: '1px solid var(--color-border)',
              borderRadius: 6,
              background: 'var(--color-surface)',
              color: 'var(--color-text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Settings size={16} />
          </button>
        </div>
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
          const target = item.to ? `/projects/${projectId}/${item.to}` : `/projects/${projectId}`;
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
