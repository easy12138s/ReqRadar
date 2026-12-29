import { useRef } from 'react';
import { NavLink, Outlet, useLocation, useParams } from 'react-router-dom';

const TABS = [
  { key: 'overview', label: '概览', path: '', exact: true },
  { key: 'blueprint', label: '画像蓝图', path: '/blueprint' },
  { key: 'modules', label: '模块与代码', path: '/modules' },
  { key: 'graph', label: '关系图谱', path: '/graph' },
  { key: 'evolution', label: '演进', path: '/evolution' },
];

export default function ProjectCognitionShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const location = useLocation();
  const base = `/projects/${projectId}/cognition`;
  const refs = useRef<Array<HTMLAnchorElement | null>>([]);

  const isActive = (tab: (typeof TABS)[number]) => {
    if (tab.exact) return location.pathname === base || location.pathname === `${base}/` || location.pathname.includes('/profile');
    return location.pathname === `${base}${tab.path}` || location.pathname.startsWith(`${base}${tab.path}/`);
  };

  const onKeyDown = (event: React.KeyboardEvent, index: number) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    let next = index;
    if (event.key === 'ArrowLeft') next = (index - 1 + TABS.length) % TABS.length;
    if (event.key === 'ArrowRight') next = (index + 1) % TABS.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = TABS.length - 1;
    refs.current[next]?.focus();
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <nav className="rr-tabs" aria-label="项目认知导航" role="tablist">
        {TABS.map((tab, idx) => {
          const active = isActive(tab);
          return (
            <NavLink
              key={tab.key}
              ref={(el) => { refs.current[idx] = el; }}
              to={`${base}${tab.path}`}
              end={tab.exact}
              role="tab"
              aria-selected={active}
              className={() => `rr-tab${active ? ' active' : ''}`}
              onKeyDown={(e) => onKeyDown(e, idx)}
            >
              {tab.label}
            </NavLink>
          );
        })}
      </nav>
      <Outlet />
    </div>
  );
}
