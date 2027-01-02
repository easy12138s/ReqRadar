import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  Bell,
  FileStack,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  Menu,
  Search,
  Settings,
  UserRound,
} from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { isGlobalAdmin } from '@/hooks/usePermission';
import { listSessions } from '@/api/sessions';
import { listNotifications } from '@/api/analysis';
import { buildBreadcrumbItems } from '@/utils/routes';
import { formatDateTime, formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { recordRecentVisit } from '@/utils/recentVisits';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';
import StatusBadge from '@/components/ui/StatusBadge';
import AppBreadcrumb from '@/components/AppBreadcrumb';
import GlobalSearchDialog from '@/components/GlobalSearchDialog';

interface NavItemDef {
  key: string;
  label: string;
  icon: React.ReactNode;
  path: string;
  match: (pathname: string) => boolean;
  adminOnly?: boolean;
}

const NAV_ITEMS: NavItemDef[] = [
  {
    key: 'dashboard',
    label: '工作台',
    icon: <LayoutDashboard size={15} />,
    path: '/dashboard',
    match: (p) => p === '/dashboard' || p === '/',
  },
  {
    key: 'projects',
    label: '项目',
    icon: <FolderKanban size={15} />,
    path: '/projects',
    match: (p) => p.startsWith('/projects'),
  },
  {
    key: 'requirements',
    label: '需求库',
    icon: <FileStack size={15} />,
    path: '/requirements',
    match: (p) => p.startsWith('/requirements'),
  },
  {
    key: 'analysis',
    label: '分析中心',
    icon: <Activity size={15} />,
    path: '/analysis',
    match: (p) => p.startsWith('/analysis') || p.startsWith('/sessions'),
  },
  {
    key: 'settings',
    label: '系统设置',
    icon: <Settings size={15} />,
    path: '/settings/general',
    match: (p) => p.startsWith('/settings') || p.startsWith('/integrations'),
    adminOnly: true,
  },
];

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const location = useLocation();
  const admin = isGlobalAdmin(user);
  const [searchOpen, setSearchOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const mobileNavRef = useRef<HTMLDivElement>(null);
  const [announcement, setAnnouncement] = useState('');

  const navItems = useMemo(() => NAV_ITEMS.filter((item) => !item.adminOnly || admin), [admin]);

  useEffect(() => {
    mainRef.current?.scrollTo?.({ top: 0 });
    setMobileNavOpen(false);
    setSearchOpen(false);
    const first = mainRef.current?.querySelector('h1');
    if (first) setAnnouncement(first.textContent ?? '');
  }, [location.pathname]);

  useEffect(() => {
    if (location.pathname === '/search') return;
    let label = mainRef.current?.querySelector('h1')?.textContent?.trim()
      || buildBreadcrumbItems(location.pathname).slice(-1)[0]?.label
      || location.pathname;
    const sessionMatch = location.pathname.match(/^\/(?:analysis\/)?sessions\/([^/]+)/);
    if (sessionMatch && (!label || label === '会话详情' || label === '分析详情')) {
      label = `会话 ${sessionMatch[1].slice(0, 8)}`;
    }
    recordRecentVisit(`${location.pathname}${location.search}`, label);
  }, [location.pathname, location.search]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const onDoc = (e: MouseEvent) => {
      if (mobileNavRef.current && !mobileNavRef.current.contains(e.target as Node)) setMobileNavOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setMobileNavOpen(false); };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDoc); document.removeEventListener('keydown', onKey); };
  }, [mobileNavOpen]);

  const isProjectContext = /^\/projects\/[^/]+/.test(location.pathname) && !location.pathname.startsWith('/projects/new');
  const isSessionDetailContext = /^(\/sessions\/[^/]+|\/analysis\/sessions\/[^/]+)$/.test(location.pathname);
  const contentClass = isProjectContext || isSessionDetailContext
    ? 'app-content rr-project-content'
    : 'app-content rr-content';

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link" onClick={(e) => { e.preventDefault(); mainRef.current?.focus(); }}>
        跳到主内容
      </a>
      <div className="app-main">
        <header className="app-topbar">
          <Link to="/dashboard" className="app-topbar-logo" aria-label="ReqRadar 工作台">
            <span className="app-logo-mark">R</span>
            <span className="app-topbar-brand">ReqRadar</span>
          </Link>

          <div className="app-mobile-nav-root" ref={mobileNavRef}>
            <button
              type="button"
              className="app-mobile-menu-btn"
              aria-label="打开导航菜单"
              aria-expanded={mobileNavOpen}
              onClick={() => setMobileNavOpen((v) => !v)}
            >
              <Menu size={18} />
            </button>
            {mobileNavOpen && (
              <nav className="app-mobile-nav-panel" aria-label="移动端导航">
                {navItems.map((item) => (
                  <NavLink
                    key={item.key}
                    to={item.path}
                    className={() => `app-mobile-nav-link${item.match(location.pathname) ? ' active' : ''}`}
                    onClick={() => setMobileNavOpen(false)}
                  >
                    {item.icon}
                    <span>{item.label}</span>
                  </NavLink>
                ))}
              </nav>
            )}
          </div>

          <nav className="app-topnav" aria-label="主导航">
            {navItems.map((item) => (
              <NavLink
                key={item.key}
                to={item.path}
                className={() => `app-topnav-link${item.match(location.pathname) ? ' active' : ''}`}
                aria-current={item.match(location.pathname) ? 'page' : undefined}
              >
                {item.icon}
                <span>{item.label}</span>
              </NavLink>
            ))}
          </nav>

          <TopbarActions
            admin={admin}
            username={user?.username ?? '未知用户'}
            role={user?.role ?? '用户'}
            onLogout={logout}
            onOpenSearch={() => setSearchOpen(true)}
          />
        </header>

        <main id="main-content" ref={mainRef} className={contentClass} tabIndex={-1}>
          <div className="sr-only" aria-live="polite">{announcement}</div>
          {!isProjectContext && !isSessionDetailContext && <AppBreadcrumb className="app-breadcrumb-content" />}
          {children}
        </main>
      </div>

      <GlobalSearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} admin={admin} />
    </div>
  );
}

function TopbarActions({
  admin,
  username,
  role,
  onLogout,
  onOpenSearch,
}: {
  admin: boolean;
  username: string;
  role: string;
  onLogout: () => void;
  onOpenSearch: () => void;
}) {
  const navigate = useNavigate();
  const [bellOpen, setBellOpen] = useState(false);
  const [userOpen, setUserOpen] = useState(false);
  const bellRef = useRef<HTMLDivElement>(null);
  const userRef = useRef<HTMLDivElement>(null);

  const { data: notificationsData } = useQuery({
    queryKey: ['notifications', 'unread'],
    queryFn: () => listNotifications(true),
    refetchInterval: 60_000,
    retry: false,
  });
  const unreadCount = (notificationsData?.notifications ?? []).length;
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
    width: 34,
    height: 34,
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
    <div className="app-topbar-actions-wrap">
      <button
        type="button"
        style={iconStyle}
        aria-label="搜索"
        title="搜索（Ctrl+K / ⌘K）"
        onClick={onOpenSearch}
      >
        <Search size={18} />
      </button>

      <div className="app-topbar-actions">
        <div ref={bellRef} style={{ position: 'relative' }}>
          <button
            type="button"
            style={iconStyle}
            aria-label={`通知（最近会话动态）${unreadCount > 0 ? `，${unreadCount} 条未读` : ''}`}
            aria-expanded={bellOpen}
            onClick={() => { setBellOpen((v) => !v); setUserOpen(false); }}
          >
            <Bell size={17} />
            {unreadCount > 0 && (
              <span style={{ position: 'absolute', top: 4, right: 3, minWidth: 15, height: 15, padding: '0 3px', borderRadius: 999, background: 'var(--state-error)', color: '#fff', fontSize: 10, lineHeight: '15px', textAlign: 'center' }} aria-hidden>
                {unreadCount > 99 ? '99+' : unreadCount}
              </span>
            )}
          </button>
          {bellOpen && (
            <div style={{ position: 'absolute', top: 40, right: 0, width: 330, background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)', zIndex: 120, overflow: 'hidden' }}>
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
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, height: 34, padding: '0 6px', border: '1px solid transparent', borderRadius: 'var(--radius-md)', background: 'transparent', color: 'var(--color-text-secondary)', cursor: 'pointer' }}
          >
            <span style={{ width: 24, height: 24, borderRadius: '50%', background: 'var(--color-bg-secondary)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontWeight: 600, fontSize: 12 }}>
              {username.charAt(0).toUpperCase()}
            </span>
            <span className="app-topbar-username rr-truncate" style={{ fontSize: 'var(--text-sm)', maxWidth: 84 }}>{username}</span>
          </button>
          {userOpen && (
            <div role="menu" style={{ position: 'absolute', right: 0, top: 40, width: 200, background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)', zIndex: 120, padding: 4 }}>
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
    </div>
  );
}
