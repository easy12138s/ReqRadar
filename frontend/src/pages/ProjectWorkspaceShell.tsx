import { NavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select } from 'antd';
import { Settings } from 'lucide-react';
import { getProject, listProjects } from '@/api/projects';
import { usePermission } from '@/hooks/usePermission';
import IconButton from '@/components/ui/IconButton';
import AppBreadcrumb from '@/components/AppBreadcrumb';

export const PROJECT_NAV_ITEMS = [
  { to: '', label: '总览', title: '项目状态与工作入口', match: (p: string, base: string) => p === base || p === `${base}/` },
  { to: 'cognition', label: '认知', title: '项目画像、结构关系、知识与历史', match: (p: string, base: string) => p.startsWith(`${base}/cognition`) },
  { to: 'analysis', label: '变更分析', title: '当前项目的变更分析任务', match: (p: string, base: string) => p.startsWith(`${base}/analysis`) },
  { to: 'sources', label: '数据源', title: '代码仓库、上传目录与索引构建', match: (p: string, base: string) => p.startsWith(`${base}/sources`) },
];

export function ProjectSwitcher({ projectId }: { projectId: string }) {
  const navigate = useNavigate();
  const location = useLocation();
  const { data } = useQuery({
    queryKey: ['projects', 'switcher'],
    queryFn: () => listProjects({ limit: 100 }),
    staleTime: 60_000,
  });
  const projects = data?.items ?? [];
  const hasCurrentProject = projects.some((p) => p.id === projectId);
  return (
    <Select
      aria-label="当前项目切换器"
      showSearch
      optionFilterProp="label"
      value={hasCurrentProject ? projectId : undefined}
      size="small"
      className="project-switcher-select"
      style={{ width: 176, flexShrink: 0 }}
      options={projects.map((p) => ({ value: p.id, label: p.name }))}
      placeholder="切换项目"
      onChange={(next) => {
        if (next === projectId) return;
        const match = /^\/projects\/[^/]+(\/.*)?$/.exec(location.pathname);
        const rest = match?.[1] ?? '';
        const allowed = ['/cognition', '/analysis', '/sources', '/evaluation', '/settings/general'];
        const targetRest = allowed.some((prefix) => rest.startsWith(prefix)) ? rest : '';
        navigate(`/projects/${next}${targetRest}`);
      }}
      notFoundContent="暂无项目"
    />
  );
}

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

  return (
    <div className="project-workspace">
      <div className="project-context-bar">
        <div className="project-context-identity">
          <h1 className="project-context-name" title={project?.name}>{project?.name ?? '项目工作空间'}</h1>
          <ProjectSwitcher projectId={projectId} />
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

        {perm.canManage && (
          <div className="project-context-actions">
            <IconButton label="项目设置" variant="secondary" onClick={() => navigate(`${base}/settings/general`)}>
              <Settings size={16} />
            </IconButton>
          </div>
        )}
      </div>

      <div className="project-shell-body">
        <AppBreadcrumb className="app-breadcrumb-content" />
        <Outlet />
      </div>
    </div>
  );
}
