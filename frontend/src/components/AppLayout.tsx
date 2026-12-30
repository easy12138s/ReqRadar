import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select } from 'antd';
import {
  Activity,
  Bell,
  ChevronLeft,
  ChevronRight,
  FileStack,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  Menu,
  Plus,
  Search,
  Settings,
  UserRound,
} from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { isGlobalAdmin } from '@/hooks/usePermission';
import { getProjectCapabilities, hasAnyProjectWrite } from '@/utils/projectCapabilities';
import { getSession, listSessions } from '@/api/sessions';
import { getProject, listProjects } from '@/api/projects';
import { globalSearch } from '@/api/search';
import { buildBreadcrumbItems } from '@/utils/routes';
import { formatDateTime, formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';
import StatusBadge from '@/components/ui/StatusBadge';

interface NavItemDef {
  key: string;
  label: string;
  icon: React.ReactNode;
  path: string;
  match: (pathname: string) => boolean;
}

const COLLAPSE_KEY = 'rr-sidebar-collapsed';

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const admin = isGlobalAdmin(user);
  const canCreateAnalysis = admin || hasAnyProjectWrite(user);
  const [collapsed, setCollapsed] = useState(() => {
    const stored = localStorage.getItem(COLLAPSE_KEY);
    if (stored != null) return stored === '1';
    return typeof window !== 'undefined' ? window.innerWidth < 1200 : false;
  });
  const [mobileOpen, setMobileOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const [announcement, setAnnouncement] = useState('');

  useEffect(() => {
    const onResize = () => {
      if (window.innerWidth < 1200 && !localStorage.getItem(COLLAPSE_KEY)) setCollapsed(true);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
    setMobileOpen(false);
    const first = mainRef.current?.querySelector('h1');
    if (first) setAnnouncement(first.textContent ?? '');
  }, [location.pathname]);

  const toggleCollapse = () => {
    const next = !collapsed;
    setCollapsed(next);
    localStorage.setItem(COLLAPSE_KEY, next ? '1' : '0');
  };

  const navItems: NavItemDef[] = [
    {
      key: 'dashboard',
      label: '工作台',
      icon: <LayoutDashboard size={18} />,
      path: '/dashboard',
      match: (p) => p === '/dashboard' || p === '/',
    },
    {
      key: 'projects',
      label: '项目',
      icon: <FolderKanban size={18} />,
      path: '/projects',
      match: (p) => p.startsWith('/projects'),
    },
    {
      key: 'requirements',
      label: '需求',
      icon: <FileStack size={18} />,
      path: '/requirements',
      match: (p) => p.startsWith('/requirements'),
    },
    {
      key: 'analysis',
      label: '分析',
      icon: <Activity size={18} />,
      path: '/analysis',
      match: (p) => p.startsWith('/analysis') || p.startsWith('/sessions'),
    },
  ];
  const settingsItem: NavItemDef = {
    key: 'settings',
    label: '系统设置',
    icon: <Settings size={18} />,
    path: '/settings/general',
    match: (p) => p.startsWith('/settings') || p.startsWith('/integrations'),
  };

  const projectIdMatch = /^\/projects\/([^/]+)/.exec(location.pathname);
  const projectId = projectIdMatch && projectIdMatch[1] !== 'new' ? projectIdMatch[1] : null;
  const sessionIdMatch = /^\/sessions\/([^/]+)/.exec(location.pathname);
  const sessionId = sessionIdMatch ? sessionIdMatch[1] : null;
  const canViewProject = projectId ? getProjectCapabilities(user, projectId).canView : false;

  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId && canViewProject,
    staleTime: 60_000,
    retry: false,
  });
  const sessionQuery = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
    staleTime: 60_000,
    retry: false,
  });

  const breadcrumbItems = useMemo(
    () =>
      buildBreadcrumbItems(location.pathname, {
        projectName: projectQuery.data?.name,
        sessionTitle: sanitizeDisplayText(sessionQuery.data?.requirement_text, 28),
      }),
    [location.pathname, projectQuery.data?.name, sessionQuery.data?.requirement_text],
  );

  const isProjectContext = location.pathname.startsWith('/projects/');
  const contentClass = isProjectContext ? 'app-content rr-project-content' : 'app-content rr-content';

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link" onClick={(e) => { e.preventDefault(); mainRef.current?.focus(); }}>
        跳到主内容
      </a>
      <aside className={`app-sidebar${collapsed ? ' collapsed' : ''}${mobileOpen ? ' mobile-open' : ''}`} aria-label="全局导航">
        <Link to="/dashboard" className="app-sidebar-logo" aria-label="ReqRadar 工作台">
          <span className="app-logo-mark">R</span>
          {!collapsed && <span>ReqRadar</span>}
        </Link>
        <nav className="app-sidebar-nav" aria-label="主导航">
          {navItems.map((item) => (
            <NavLink
              key={item.key}
              to={item.path}
              className={({ isActive }) => `app-nav-link${isActive || item.match(location.pathname) ? ' active' : ''}`}
              title={collapsed ? item.label : undefined}
            >
              {item.icon}
              {!collapsed && <span>{item.label}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="app-sidebar-footer">
          {admin && (
            <NavLink
              to={settingsItem.path}
              className={() => `app-nav-link${settingsItem.match(location.pathname) ? ' active' : ''}`}
              title={collapsed ? settingsItem.label : undefined}
            >
              {settingsItem.icon}
              {!collapsed && <span>{settingsItem.label}</span>}
            </NavLink>
          )}
          <button type="button" className="app-sidebar-collapse" onClick={toggleCollapse} aria-label={collapsed ? '展开侧栏' : '折叠侧栏'}>
            {collapsed ? <ChevronRight size={16} /> : <><ChevronLeft size={16} /><span>折叠侧栏</span></>}
          </button>
        </div>
      </aside>

      <div className="app-main">
        <header className="app-topbar">
          <button
            type="button"
            className="rr-icon-btn-mobile"
            aria-label="打开导航"
            onClick={() => setMobileOpen((v) => !v)}
            style={{ display: 'none', border: 'none', background: 'transparent', color: 'var(--color-text-secondary)', cursor: 'pointer' }}
          >
            <Menu size={18} />
          </button>

          <nav className="app-breadcrumb" aria-label="面包屑">
            {breadcrumbItems.map((item, idx) => {
              const last = idx === breadcrumbItems.length - 1;
              return (
                <span key={`${item.label}-${idx}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, minWidth: 0 }}>
                  {idx > 0 && <span className="crumb-sep" aria-hidden>/</span>}
                  {item.to && !last ? (
                    <Link to={item.to}>{item.label}</Link>
                  ) : (
                    <span className={last ? 'crumb-current' : undefined} aria-current={last ? 'page' : undefined} title={item.label}>
                      {item.label}
                    </span>
                  )}
                </span>
              );
            })}
          </nav>

          {projectId && canViewProject && <TopbarProjectSwitcher projectId={projectId} />}
          <div style={{ flex: 1 }} />
          <SearchBox />
          {canCreateAnalysis && (
            <button
              type="button"
              className="rr-new-analysis-btn"
              onClick={() => navigate(projectId ? `/analysis/new?projectId=${projectId}` : '/analysis/new')}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                height: 32,
                padding: '0 12px',
                border: '1px solid var(--color-primary)',
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-primary)',
                color: 'var(--color-text-inverse)',
                fontSize: 'var(--text-sm)',
                fontWeight: 500,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
              }}
            >
              <Plus size={14} /> 新建分析
            </button>
          )}
          <TopbarActions admin={admin} onLogout={logout} username={user?.username ?? '未知用户'} role={user?.role ?? '用户'} />
        </header>

        <main id="main-content" ref={mainRef} className={contentClass} tabIndex={-1}>
          <div className="sr-only" aria-live="polite">{announcement}</div>
          {children}
        </main>
      </div>
    </div>
  );
}

function TopbarProjectSwitcher({ projectId }: { projectId: string }) {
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
      style={{ width: 190, flexShrink: 0 }}
      size="small"
      options={projects.map((p) => ({ value: p.id, label: p.name }))}
      placeholder="选择项目"
      onChange={(next) => {
        if (next === projectId) return;
        const match = /^\/projects\/[^/]+(\/.*)?$/.exec(location.pathname);
        const rest = match?.[1] ?? '';
        const allowed = ['/cognition', '/knowledge', '/sources', '/evaluation', '/settings/general'];
        const targetRest = allowed.some((prefix) => rest.startsWith(prefix)) ? rest : '';
        navigate(`/projects/${next}${targetRest}`);
      }}
      notFoundContent="暂无项目"
    />
  );
}

export function SearchBox() {
  const navigate = useNavigate();
  const location = useLocation();
  const onSearchPage = location.pathname === '/search';
  const searchPageQuery = onSearchPage ? (new URLSearchParams(location.search).get('q') ?? '') : null;
  const [query, setQuery] = useState(() => searchPageQuery ?? '');
  const [debounced, setDebounced] = useState(query.trim());
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (searchPageQuery !== null) setQuery(searchPageQuery);
  }, [searchPageQuery]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    setOpen(false);
    setActiveIndex(-1);
  }, [location.pathname, location.search]);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  const kw = debounced;
  const { data, isFetching, isError } = useQuery({
    queryKey: ['global-search', 'topbar', kw],
    queryFn: () => globalSearch({ q: kw, limit: 6 }),
    enabled: kw.length > 0 && !onSearchPage,
    staleTime: 10_000,
    retry: false,
  });

  const options = useMemo(() => {
    if (!kw || !data) return [] as Array<{ key: string; label: string; sub: string; to: string; group: string }>;
    const rows: Array<{ key: string; label: string; sub: string; to: string; group: string }> = [];
    (data.projects ?? []).slice(0, 3).forEach((p) => rows.push({ key: `p-${p.id}`, label: p.name, sub: '项目', to: `/projects/${p.id}`, group: '项目' }));
    (data.sessions ?? []).slice(0, 3).forEach((s) => rows.push({ key: `s-${s.session_id}`, label: sanitizeDisplayText(s.requirement_text, 42) || '未命名会话', sub: formatTimeAgo(s.created_at), to: `/sessions/${s.session_id}`, group: '会话' }));
    (data.knowledge ?? []).slice(0, 3).forEach((k) => rows.push({
      key: `k-${k.project_id}-${k.knowledge_id}`,
      label: k.title || k.topic,
      sub: k.project_name || '知识',
      to: k.project_id ? `/projects/${k.project_id}/knowledge/assets?node=${k.knowledge_id}` : '/projects',
      group: '知识',
    }));
    return rows;
  }, [data, kw]);

  const showPanel = open && query.trim().length > 0 && !onSearchPage;
  const total = options.length;

  const submit = (value?: string) => {
    const q = (value ?? query).trim();
    if (!q) return;
    setOpen(false);
    navigate(`/search?q=${encodeURIComponent(q)}`);
  };

  return (
    <div className="app-search-wrap" ref={rootRef}>
      <Search size={15} className="app-search-icon" aria-hidden />
      <input
        type="text"
        role="combobox"
        aria-expanded={showPanel}
        aria-controls="global-search-listbox"
        aria-autocomplete="list"
        aria-label="全局搜索项目、需求、知识、会话"
        placeholder="搜索项目、需求、知识、会话…"
        value={query}
        onChange={(e) => { setQuery(e.target.value); setOpen(true); setActiveIndex(-1); }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') { setOpen(false); setActiveIndex(-1); return; }
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            setOpen(true);
            if (total > 0) setActiveIndex((i) => (i + 1) % total);
            return;
          }
          if (e.key === 'ArrowUp') {
            e.preventDefault();
            if (total > 0) setActiveIndex((i) => (i <= 0 ? total - 1 : i - 1));
            return;
          }
          if (e.key === 'Enter') {
            e.preventDefault();
            if (activeIndex >= 0 && options[activeIndex]) {
              setOpen(false);
              navigate(options[activeIndex].to);
            } else {
              submit();
            }
          }
        }}
        className="app-search-input"
      />
      {showPanel && (
        <div className="app-search-panel" id="global-search-listbox" role="listbox" aria-label="搜索结果建议">
          {isFetching && options.length === 0 ? (
            <div className="app-search-item" style={{ color: 'var(--color-text-tertiary)' }}>搜索中…</div>
          ) : isError ? (
            <div className="app-search-item" style={{ color: 'var(--state-error)' }}>搜索失败，按 Enter 前往结果页重试</div>
          ) : options.length === 0 ? (
            <div className="app-search-item" style={{ color: 'var(--color-text-tertiary)' }}>无匹配结果，按 Enter 查看全局搜索</div>
          ) : (
            <>
              {options.map((opt, idx) => (
                <div key={opt.key}>
                  {(idx === 0 || options[idx - 1].group !== opt.group) && <div className="app-search-group">{opt.group}</div>}
                  <button
                    type="button"
                    role="option"
                    aria-selected={activeIndex === idx}
                    className="app-search-item"
                    onMouseEnter={() => setActiveIndex(idx)}
                    onMouseDown={(e) => { e.preventDefault(); setOpen(false); navigate(opt.to); }}
                  >
                    <span className="rr-truncate">{opt.label}</span>
                    <span style={{ color: 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)', flexShrink: 0 }}>{opt.sub}</span>
                  </button>
                </div>
              ))}
              <button
                type="button"
                className="app-search-item"
                style={{ borderTop: '1px solid var(--color-divider)', color: 'var(--rr-accent)', marginTop: 4 }}
                onMouseDown={(e) => { e.preventDefault(); submit(); }}
              >
                <span>查看全部结果</span>
                <span style={{ fontSize: 'var(--text-xs)' }}>{total} 条预览</span>
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function TopbarActions({ admin, username, role, onLogout }: { admin: boolean; username: string; role: string; onLogout: () => void }) {
  const navigate = useNavigate();
  const [bellOpen, setBellOpen] = useState(false);
  const [userOpen, setUserOpen] = useState(false);
  const bellRef = useRef<HTMLDivElement>(null);
  const userRef = useRef<HTMLDivElement>(null);

  const { data: sessionsData } = useQuery({
    queryKey: ['notifications', 'recent-sessions'],
    queryFn: () => listSessions({ limit: 10 }),
    refetchInterval: 60_000,
  });
  const notifications = useMemo(
    () =>
      (sessionsData?.sessions ?? []).slice(0, 8).map((s) => ({
        id: s.session_id,
        text: s.requirement_text ? sanitizeDisplayText(s.requirement_text, 36) : '未命名会话',
        time: s.created_at,
        status: s.status,
      })),
    [sessionsData],
  );

  useEffect(() => {
    if (!bellOpen && !userOpen) return;
    const onDoc = (e: MouseEvent) => {
      if (bellOpen && bellRef.current && !bellRef.current.contains(e.target as Node)) setBellOpen(false);
      if (userOpen && userRef.current && !userRef.current.contains(e.target as Node)) setUserOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setBellOpen(false); setUserOpen(false); }
    };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDoc); document.removeEventListener('keydown', onKey); };
  }, [bellOpen, userOpen]);

  const iconStyle: React.CSSProperties = {
    position: 'relative',
    width: 32,
    height: 32,
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    border: '1px solid transparent',
    borderRadius: 'var(--radius-md)',
    background: 'transparent',
    color: 'var(--color-text-secondary)',
    cursor: 'pointer',
  };

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
      <div ref={bellRef} style={{ position: 'relative' }}>
        <button
          type="button"
          style={iconStyle}
          aria-label={`通知（最近会话动态）${notifications.length ? `，${notifications.length} 条` : ''}`}
          aria-expanded={bellOpen}
          onClick={() => { setBellOpen((v) => !v); setUserOpen(false); }}
        >
          <Bell size={17} />
          {notifications.length > 0 && (
            <span style={{ position: 'absolute', top: 6, right: 7, width: 6, height: 6, borderRadius: '50%', background: 'var(--rr-accent)' }} aria-hidden />
          )}
        </button>
        {bellOpen && (
          <div style={{ position: 'absolute', top: 38, right: 0, width: 330, background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)', zIndex: 120, overflow: 'hidden' }}>
            <div style={{ padding: '10px 14px', borderBottom: '1px solid var(--color-divider)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: 'var(--text-sm)' }}>最近会话动态</strong>
              <button type="button" className="knowledge-link-btn" onClick={() => { setBellOpen(false); navigate('/analysis'); }}>全部分析</button>
            </div>
            {notifications.length === 0 ? (
              <div style={{ padding: '20px 14px', fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', textAlign: 'center' }}>
                暂无最近会话动态
              </div>
            ) : (
              <div style={{ maxHeight: 320, overflowY: 'auto' }}>
                {notifications.map((n) => {
                  const cfg = sessionStatusConfig[n.status as SessionStatus];
                  return (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => { setBellOpen(false); navigate(`/sessions/${n.id}`); }}
                      style={{ display: 'block', width: '100%', padding: '10px 14px', border: 'none', borderBottom: '1px solid var(--color-divider)', background: 'transparent', cursor: 'pointer', textAlign: 'left' }}
                    >
                      <div className="rr-truncate" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{n.text}</div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 4, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                        <StatusBadge label={cfg?.label ?? n.status} tone={cfg?.tone ?? 'neutral'} size="small" />
                        <span title={formatDateTime(n.time)}>{formatTimeAgo(n.time)}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      <div ref={userRef} style={{ position: 'relative' }}>
        <button
          type="button"
          onClick={() => { setUserOpen((v) => !v); setBellOpen(false); }}
          aria-expanded={userOpen}
          aria-label="用户菜单"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 6, height: 32, padding: '0 6px', border: '1px solid transparent', borderRadius: 'var(--radius-md)', background: 'transparent', color: 'var(--color-text-secondary)', cursor: 'pointer' }}
        >
          <span style={{ width: 24, height: 24, borderRadius: '50%', background: 'var(--color-bg-secondary)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontWeight: 600, fontSize: 12 }}>
            {username.charAt(0).toUpperCase()}
          </span>
          <span style={{ fontSize: 'var(--text-sm)', maxWidth: 84 }} className="rr-truncate">{username}</span>
        </button>
        {userOpen && (
          <div role="menu" style={{ position: 'absolute', right: 0, top: 38, width: 200, background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)', zIndex: 120, padding: 4 }}>
            <div style={{ padding: '8px 10px', borderBottom: '1px solid var(--color-divider)', marginBottom: 4 }}>
              <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600 }}>{username}</div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', display: 'flex', alignItems: 'center', gap: 4 }}>
                <UserRound size={11} /> {admin ? '全局管理员' : role}
              </div>
            </div>
            {admin && (
              <button type="button" role="menuitem" className="app-search-item" onClick={() => { setUserOpen(false); navigate('/settings/general'); }}>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}><Settings size={14} /> 系统设置</span>
              </button>
            )}
            <button type="button" role="menuitem" className="app-search-item" onClick={() => { setUserOpen(false); onLogout(); navigate('/login'); }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}><LogOut size={14} /> 退出登录</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
