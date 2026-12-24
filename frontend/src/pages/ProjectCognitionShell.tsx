import { Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Boxes, GitBranch, History, LayoutDashboard } from 'lucide-react';
import type { ReactNode } from 'react';
import { getProject } from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';

interface TabDef {
  key: string;
  label: string;
  path: string;
  icon: ReactNode;
  exact?: boolean;
}

export default function ProjectCognitionShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
  });

  const base = `/projects/${projectId}/cognition`;
  const tabs: TabDef[] = [
    { key: 'overview', label: '认知概览', path: base, icon: <LayoutDashboard size={14} />, exact: true },
    { key: 'blueprint', label: '认知蓝图', path: `${base}/blueprint`, icon: <BookOpen size={14} /> },
    { key: 'graph', label: '认知图谱', path: `${base}/graph`, icon: <GitBranch size={14} /> },
    { key: 'modules', label: '业务模块', path: `${base}/modules`, icon: <Boxes size={14} /> },
    { key: 'evolution', label: '认知演进', path: `${base}/evolution`, icon: <History size={14} /> },
  ];

  const isActive = (tab: TabDef) => {
    if (tab.exact) return location.pathname === tab.path || location.pathname === `${tab.path}/`;
    return location.pathname === tab.path || location.pathname.startsWith(`${tab.path}/`);
  };

  return (
    <div>
      <PageHeader
        title="项目认知"
        subtitle={project?.name ? `${project.name} · 项目业务、架构与关系理解` : '项目业务、架构与关系理解'}
      />
      <div role="tablist" aria-label="项目认知导航" className="knowledge-tabs">
        {tabs.map((tab) => {
          const active = isActive(tab);
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`knowledge-tab${active ? ' active' : ''}`}
              onClick={() => navigate(tab.path)}
            >
              {tab.icon}
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>
      <div style={{ paddingTop: 4 }}>
        <Outlet />
      </div>
    </div>
  );
}
