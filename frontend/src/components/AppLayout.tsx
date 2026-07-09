import { useState, useMemo } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import {
  LayoutDashboard,
  Activity,
  BookOpen,
  FolderKanban,
  PlusCircle,
  Settings,
  Search,
  Bell,
  LogOut,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useAuth } from '@/context/AuthContext';

/** 侧边栏导航项定义 */
interface NavItemDef {
  key: string;
  label: string;
  icon: ReactNode;
  path: string;
  /** 用于匹配 active 状态的前缀列表 */
  matchPrefixes: string[];
  accentIcon?: boolean;
}

/** 主导航项 */
const mainNavItems: NavItemDef[] = [
  { key: 'dashboard', label: 'Dashboard', icon: <LayoutDashboard size={18} />, path: '/dashboard', matchPrefixes: ['/dashboard'] },
  { key: 'sessions', label: '分析会话', icon: <Activity size={18} />, path: '/sessions', matchPrefixes: ['/sessions'] },
  { key: 'knowledge', label: '知识库', icon: <BookOpen size={18} />, path: '/knowledge', matchPrefixes: ['/knowledge'] },
  { key: 'projects', label: '项目管理', icon: <FolderKanban size={18} />, path: '/projects', matchPrefixes: ['/projects'] },
];

/** 新建分析项（分隔线下方） */
const actionNavItems: NavItemDef[] = [
  { key: 'new-analysis', label: '新建分析', icon: <PlusCircle size={18} />, path: '/analysis/new', matchPrefixes: ['/analysis/new'], accentIcon: true },
];

/** 底部导航项 */
const bottomNavItems: NavItemDef[] = [
  { key: 'settings', label: '系统设置', icon: <Settings size={18} />, path: '/settings', matchPrefixes: ['/settings'] },
];

/**
 * 根据当前路径生成面包屑文本
 * 规则：取路径第一段，映射为中文标签；详情页追加 ID 片段
 */
function useBreadcrumb(): string {
  const { pathname } = useLocation();
  return useMemo(() => {
    const segments = pathname.split('/').filter(Boolean);
    if (segments.length === 0) return 'Dashboard';
    const rootMap: Record<string, string> = {
      dashboard: 'Dashboard',
      sessions: '分析会话',
      analysis: '新建分析',
      knowledge: '知识库',
      projects: '项目管理',
      settings: '系统设置',
    };
    const root = rootMap[segments[0]] ?? segments[0];
    if (segments.length === 1) return root;
    // 详情页：root / id
    return `${root} / ${segments.slice(1).join('/')}`;
  }, [pathname]);
}

/** 单个导航项 */
function NavItem({ item, active, onClick }: { item: NavItemDef; active: boolean; onClick: () => void }) {
  const [hovered, setHovered] = useState(false);
  return (
    <a
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '12px',
        padding: '10px 16px',
        fontSize: 'var(--text-sm)',
        color: active ? '#FFFFFF' : '#AAAAAA',
        textDecoration: 'none',
        borderLeft: '2px solid',
        borderColor: active ? '#7C3AED' : 'transparent',
        background: active ? '#252525' : hovered ? '#1E1E1E' : 'transparent',
        cursor: 'pointer',
        transition: 'background 120ms ease, color 120ms ease, border-color 120ms ease',
        whiteSpace: 'nowrap',
      }}
    >
      <span style={{ flexShrink: 0, color: item.accentIcon ? '#7C3AED' : 'inherit' }}>{item.icon}</span>
      <span style={{ minWidth: 0 }}>{item.label}</span>
    </a>
  );
}

/** 用户区域 */
function UserArea({ username, role, onLogout }: { username: string; role: string; onLogout: () => void }) {
  const [hovered, setHovered] = useState(false);
  const initial = username.charAt(0).toUpperCase();

  return (
    <div
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{ position: 'relative' }}
    >
      <div
        style={{
          padding: '16px',
          borderTop: '1px solid #2A2A2A',
          display: 'flex',
          alignItems: 'center',
          gap: '10px',
          cursor: 'pointer',
          background: hovered ? '#1E1E1E' : 'transparent',
          transition: 'background var(--transition-fast)',
        }}
      >
        <div
          style={{
            width: '32px',
            height: '32px',
            minWidth: '32px',
            borderRadius: '50%',
            background: '#333333',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#FFFFFF',
            fontSize: 'var(--text-xs)',
            fontWeight: 600,
          }}
        >
          {initial}
        </div>
        <div style={{ minWidth: 0, flex: 1, overflow: 'hidden' }}>
          <div style={{ fontSize: 'var(--text-sm)', color: '#AAAAAA', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {username}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: '#666666', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {role}
          </div>
        </div>
        {hovered && (
          <button
            onClick={(e) => {
              e.stopPropagation();
              onLogout();
            }}
            style={{
              border: 'none',
              background: 'transparent',
              color: '#888888',
              cursor: 'pointer',
              padding: '4px',
              display: 'flex',
              alignItems: 'center',
            }}
            title="退出登录"
          >
            <LogOut size={16} />
          </button>
        )}
      </div>
    </div>
  );
}

export default function AppLayout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const breadcrumb = useBreadcrumb();

  /** 判断导航项是否 active */
  const isActive = (item: NavItemDef): boolean => {
    return item.matchPrefixes.some((prefix) => location.pathname.startsWith(prefix));
  };

  const handleNav = (path: string) => navigate(path);

  return (
    <div style={{ display: 'flex', height: '100vh', overflow: 'hidden' }}>
      {/* ── Sidebar ── */}
      <aside
        style={{
          width: '240px',
          minWidth: '240px',
          background: '#111111',
          flexShrink: 0,
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {/* Logo */}
        <div style={{ padding: '20px 16px 24px', display: 'flex', alignItems: 'center', gap: '10px' }}>
          <span style={{ color: '#FFFFFF', fontWeight: 600, fontSize: '1.0625rem', letterSpacing: '-0.01em', whiteSpace: 'nowrap' }}>
            ReqRadar
          </span>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              background: '#7C3AED',
              color: '#FFFFFF',
              fontSize: '10px',
              fontWeight: 600,
              padding: '2px 6px',
              borderRadius: '9999px',
              lineHeight: 1,
              letterSpacing: '0.03em',
            }}
          >
            AI
          </span>
        </div>

        {/* 主导航 */}
        <nav style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: '0 0 12px' }}>
          {mainNavItems.map((item) => (
            <NavItem key={item.key} item={item} active={isActive(item)} onClick={() => handleNav(item.path)} />
          ))}

          {/* 分隔线 */}
          <div style={{ height: '1px', background: '#2A2A2A', margin: '8px 16px' }} />

          {actionNavItems.map((item) => (
            <NavItem key={item.key} item={item} active={isActive(item)} onClick={() => handleNav(item.path)} />
          ))}
        </nav>

        {/* 底部导航 */}
        <nav style={{ padding: 0, borderTop: '1px solid #2A2A2A' }}>
          {bottomNavItems.map((item) => (
            <NavItem key={item.key} item={item} active={isActive(item)} onClick={() => handleNav(item.path)} />
          ))}
        </nav>

        {/* 用户区域 */}
        <UserArea username={user?.username ?? '未知'} role={user?.role ?? '用户'} onLogout={logout} />
      </aside>

      {/* ── Main Wrapper ── */}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden', minWidth: 0 }}>
        {/* Topbar */}
        <header
          style={{
            height: '56px',
            minHeight: '56px',
            background: '#FFFFFF',
            borderBottom: '1px solid #E2E2E2',
            display: 'flex',
            alignItems: 'center',
            padding: '0 20px',
            gap: '16px',
          }}
        >
          {/* 面包屑 */}
          <div
            style={{
              flexShrink: 0,
              fontSize: 'var(--text-sm)',
              color: '#555555',
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              minWidth: 0,
            }}
          >
            {breadcrumb}
          </div>

          {/* 弹性间隔 */}
          <div style={{ flex: 1 }} />

          {/* 搜索框 */}
          <SearchBox />

          {/* 弹性间隔 */}
          <div style={{ flex: 1 }} />

          {/* 操作图标 */}
          <TopbarIcons onSettingsClick={() => navigate('/settings')} />
        </header>

        {/* 内容区 */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px', background: '#F8F8F8' }}>{children}</div>
      </div>
    </div>
  );
}

/** 搜索框 */
function SearchBox() {
  const [focused, setFocused] = useState(false);
  return (
    <div style={{ position: 'relative', width: '320px', flexShrink: 0 }}>
      <Search
        size={16}
        style={{
          position: 'absolute',
          left: '10px',
          top: '50%',
          transform: 'translateY(-50%)',
          color: '#888888',
          pointerEvents: 'none',
        }}
      />
      <input
        type="text"
        placeholder="搜索会话、需求、知识..."
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        style={{
          width: '100%',
          height: '36px',
          padding: '0 12px 0 34px',
          fontSize: 'var(--text-sm)',
          fontFamily: 'inherit',
          background: '#F8F8F8',
          border: '1px solid',
          borderColor: focused ? '#7C3AED' : '#E2E2E2',
          borderRadius: 'var(--radius-md)',
          outline: 'none',
          color: '#111111',
          boxSizing: 'border-box',
          transition: 'border-color var(--transition-fast)',
        }}
      />
    </div>
  );
}

/** Topbar 右侧操作图标 */
function TopbarIcons({ onSettingsClick }: { onSettingsClick: () => void }) {
  const [bellHovered, setBellHovered] = useState(false);
  const [settingsHovered, setSettingsHovered] = useState(false);

  const iconBtnStyle = (hovered: boolean): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    width: '36px',
    height: '36px',
    border: 'none',
    background: hovered ? '#F2F2F2' : 'transparent',
    color: hovered ? '#333333' : '#888888',
    cursor: 'pointer',
    borderRadius: 'var(--radius-md)',
    transition: 'color var(--transition-fast), background var(--transition-fast)',
  });

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
      <button
        onMouseEnter={() => setBellHovered(true)}
        onMouseLeave={() => setBellHovered(false)}
        style={iconBtnStyle(bellHovered)}
        title="通知"
      >
        <Bell size={18} />
      </button>
      <button
        onMouseEnter={() => setSettingsHovered(true)}
        onMouseLeave={() => setSettingsHovered(false)}
        onClick={onSettingsClick}
        style={iconBtnStyle(settingsHovered)}
        title="设置"
      >
        <Settings size={18} />
      </button>
    </div>
  );
}
