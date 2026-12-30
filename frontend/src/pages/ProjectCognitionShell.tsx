import { NavLink, Outlet, useLocation, useParams } from 'react-router-dom';

export const COGNITION_NAV_ITEMS = [
  { key: 'overview', label: '全景', path: '', desc: '画像、覆盖与核心实体' },
  { key: 'structure', label: '结构与关系', path: '/structure', desc: '模块、代码与图谱' },
  { key: 'knowledge', label: '知识', path: '/knowledge', desc: '知识资产与待审批' },
  { key: 'history', label: '历史', path: '/history', desc: '变更记录与认知演进' },
];

export function isCognitionNavActive(pathname: string, base: string, path: string): boolean {
  if (!path) return pathname === base || pathname === `${base}/`;
  if (path === '/structure') return pathname === `${base}/structure` || pathname.startsWith(`${base}/structure/`) || pathname.startsWith(`${base}/modules`);
  return pathname === `${base}${path}` || pathname.startsWith(`${base}${path}/`);
}

export default function ProjectCognitionShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const location = useLocation();
  const base = `/projects/${projectId}/cognition`;

  return (
    <div className="cognition-workspace">
      <nav className="cognition-local-nav" aria-label="认知局部导航">
        <div className="cognition-local-nav-title">项目认知</div>
        {COGNITION_NAV_ITEMS.map((item) => {
          const active = isCognitionNavActive(location.pathname, base, item.path);
          return (
            <NavLink
              key={item.key}
              to={`${base}${item.path}`}
              end={!item.path}
              title={item.desc}
              className={() => `cognition-local-link${active ? ' active' : ''}`}
              aria-current={active ? 'page' : undefined}
            >
              <span>{item.label}</span>
              <small>{item.desc}</small>
            </NavLink>
          );
        })}
      </nav>
      <div className="cognition-workspace-body">
        <Outlet />
      </div>
    </div>
  );
}
