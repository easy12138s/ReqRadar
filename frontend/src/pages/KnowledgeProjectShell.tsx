import { useRef } from 'react';
import { NavLink, Outlet, useLocation, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getKnowledgeOverview } from '@/api/knowledge';
import { usePermission } from '@/hooks/usePermission';

const TABS = [
  { key: 'assets', label: '知识资产', path: '/assets' },
  { key: 'pending', label: '待审批', path: '/pending' },
  { key: 'audit', label: '变更记录', path: '/audit' },
  { key: 'quality', label: '质量维护', path: '/quality', manageOnly: true },
];

export default function KnowledgeProjectShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const location = useLocation();
  const perm = usePermission(projectId);
  const refs = useRef<Array<HTMLAnchorElement | null>>([]);
  const { data: overview } = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 15_000,
    retry: false,
  });
  const base = `/projects/${projectId}/knowledge`;
  const pendingCount = overview?.pending?.batches ?? 0;
  const tabs = TABS.filter((tab) => !tab.manageOnly || perm.canManage);

  const isActive = (tab: (typeof TABS)[number]) => {
    if (tab.key === 'assets') {
      return location.pathname === `${base}/assets` || location.pathname.includes('/knowledge/entries') || location.pathname.includes('/knowledge/manage') || location.pathname === base || location.pathname === `${base}/`;
    }
    return location.pathname === `${base}${tab.path}` || location.pathname.startsWith(`${base}${tab.path}/`);
  };

  const onKeyDown = (event: React.KeyboardEvent, index: number) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    let next = index;
    if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = tabs.length - 1;
    refs.current[next]?.focus();
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <nav className="rr-tabs" aria-label="知识库导航" role="tablist">
        {tabs.map((tab, idx) => {
          const active = isActive(tab);
          return (
            <NavLink
              key={tab.key}
              ref={(el) => { refs.current[idx] = el; }}
              to={`${base}${tab.path}`}
              role="tab"
              aria-selected={active}
              className={() => `rr-tab${active ? ' active' : ''}`}
              onKeyDown={(e) => onKeyDown(e, idx)}
            >
              {tab.label}
              {tab.key === 'pending' && pendingCount > 0 && <span className="project-tab-count">{pendingCount}</span>}
            </NavLink>
          );
        })}
      </nav>
      <Outlet />
    </div>
  );
}
