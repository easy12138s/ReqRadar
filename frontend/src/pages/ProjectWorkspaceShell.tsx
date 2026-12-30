import { NavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Settings } from 'lucide-react';
import { getProject } from '@/api/projects';
import { usePermission } from '@/hooks/usePermission';
import { projectStatusLabel, sourceTypeLabel } from '@/utils/routes';
import StatusBadge from '@/components/ui/StatusBadge';
import IconButton from '@/components/ui/IconButton';

export const PROJECT_NAV_ITEMS = [
  { to: '', label: '总览', title: '项目状态与工作入口', match: (p: string, base: string) => p === base || p === `${base}/` },
  { to: 'cognition', label: '认知', title: '项目画像、结构关系、知识与历史', match: (p: string, base: string) => p.startsWith(`${base}/cognition`) },
  { to: 'analysis', label: '变更分析', title: '当前项目的变更分析任务', match: (p: string, base: string) => p.startsWith(`${base}/analysis`) },
  { to: 'sources', label: '数据源', title: '代码仓库、上传目录与索引构建', match: (p: string, base: string) => p.startsWith(`${base}/sources`) },
];

export default function ProjectWorkspaceShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const perm = usePermission(projectId);

  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });

  const base = `/projects/${projectId}`;
  const status = project?.status ?? '';

  return (
    <div>
      <div className="project-shell-sticky">
        <div className="project-header-row">
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="project-title-line">
              <h1 title={project?.name}>{project?.name ?? '项目工作空间'}</h1>
              <StatusBadge label={projectStatusLabel(status)} tone={status === 'ready' ? 'success' : status === 'failed' || status === 'error' ? 'error' : status === 'indexing' ? 'accent' : status === 'stale' ? 'warning' : 'neutral'} dot />
              {project?.source_type && <span className="rr-muted">{sourceTypeLabel(project.source_type)}</span>}
            </div>
            {project?.description && (
              <div className="project-subline">
                <span title={project.description} className="rr-truncate" style={{ maxWidth: 720 }}>{project.description}</span>
              </div>
            )}
          </div>
          {perm.canManage && (
            <div className="project-header-actions">
              <IconButton label="项目设置" variant="secondary" onClick={() => navigate(`${base}/settings/general`)}>
                <Settings size={16} />
              </IconButton>
            </div>
          )}
        </div>

        <nav className="project-tabs" aria-label="项目导航">
          {PROJECT_NAV_ITEMS.map((item) => {
            const target = item.to ? `${base}/${item.to}` : base;
            const active = item.match(location.pathname, base);
            return (
              <NavLink
                key={item.label}
                to={target}
                end={!item.to}
                title={item.title}
                className={() => `project-tab${active ? ' active' : ''}`}
                aria-current={active ? 'page' : undefined}
              >
                {item.label}
              </NavLink>
            );
          })}
        </nav>
      </div>

      <div className="project-shell-body">
        <Outlet />
      </div>
    </div>
  );
}
