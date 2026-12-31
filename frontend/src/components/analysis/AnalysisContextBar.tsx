import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getProject } from '@/api/projects';
import { useAnalysisScope } from '@/context/AnalysisContext';

function ProjectContextBar({ projectId }: { projectId: string }) {
  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const name = projectQuery.data?.name ?? (projectQuery.isError ? projectId : '加载中…');
  return (
    <div className="analysis-context-bar" data-testid="analysis-context-bar" style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: 8 }}>
      <span>当前项目：{name}</span>
      <span aria-hidden="true">/</span>
      <Link to={`/projects/${projectId}`}>返回项目</Link>
    </div>
  );
}

/** 分析详情显式上下文条：项目空间显示当前项目与返回项目，全局空间显示返回分析中心。 */
export default function AnalysisContextBar() {
  const scope = useAnalysisScope();
  if (scope.kind === 'project') return <ProjectContextBar projectId={scope.projectId} />;
  return (
    <div className="analysis-context-bar" data-testid="analysis-context-bar" style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: 8 }}>
      <Link to="/analysis">返回分析中心</Link>
    </div>
  );
}
