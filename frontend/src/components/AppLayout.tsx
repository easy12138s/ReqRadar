import { useState, useMemo, useEffect, useRef } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  LayoutDashboard,
  Activity,
  BookOpen,
  FolderKanban,
  Settings,
  Search,
  Plug,
  Bell,
  LogOut,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useAuth } from '@/context/AuthContext';
import { getSession, listSessions } from '@/api/sessions';
import { getProject } from '@/api/projects';
import { globalSearch } from '@/api/search';
import { formatTimeAgo } from '@/utils/format';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';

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

/** 主导航项：工作台 / 项目 / 分析中心 / 知识库 / Agent 集成 */
const mainNavItems: NavItemDef[] = [
  { key: 'dashboard', label: '工作台', icon: <LayoutDashboard size={18} />, path: '/dashboard', matchPrefixes: ['/dashboard'] },
  { key: 'projects', label: '项目', icon: <FolderKanban size={18} />, path: '/projects', matchPrefixes: ['/projects'] },
  { key: 'analysis', label: '分析中心', icon: <Activity size={18} />, path: '/sessions', matchPrefixes: ['/sessions', '/analysis'] },
  { key: 'knowledge', label: '知识库', icon: <BookOpen size={18} />, path: '/knowledge', matchPrefixes: ['/knowledge'] },
  { key: 'integrations', label: 'Agent 集成', icon: <Plug size={18} />, path: '/settings/mcp', matchPrefixes: ['/settings/mcp', '/integrations'] },
];

/** 新建分析不再作为一级导航项，改为顶栏全局快捷操作 */
const actionNavItems: NavItemDef[] = [];

/** 底部导航项 */
const bottomNavItems: NavItemDef[] = [
  { key: 'settings', label: '系统设置', icon: <Settings size={18} />, path: '/settings', matchPrefixes: ['/settings'] },
];

const BREADCRUMB_ROOT_MAP: Record<string, string> = {
  dashboard: '工作台',
  sessions: '分析中心',
  analysis: '新建分析',
  knowledge: '知识库',
  projects: '项目管理',
  settings: '系统设置',
  search: '全局搜索',
};

const SESSION_SUBPAGE_MAP: Record<string, string> = {
  events: '事件流',
  report: '分析报告',
  checkpoints: '检查点',
};

const KNOWLEDGE_SUBPAGE_MAP: Record<string, string> = {
  assets: '知识资产',
  entries: '知识资产',
  graph: '认知图谱',
  pending: '待审批',
  audit: '变更记录',
  ops: '质量维护',
  quality: '质量维护',
  manage: '知识资产',
};

/** 面包屑中实体名称截断，避免过长标题撑破顶栏 */
function truncateBreadcrumbText(text: string, max = 28): string {
  const normalized = text.replace(/\s+/g, ' ').trim();
  if (!normalized) return '';
  return normalized.length > max ? `${normalized.slice(0, max)}…` : normalized;
}

/**
 * 根据当前路径生成面包屑文本
 * 规则：路由段映射为中文标签；详情页解析实体名称（项目名/需求摘要），不回显 UUID
 */
function useBreadcrumb(): string {
  const { pathname } = useLocation();
  const segments = useMemo(() => pathname.split('/').filter(Boolean), [pathname]);
  const rootSegment = segments[0] ?? 'dashboard';

  const sessionId = rootSegment === 'sessions' && segments.length >= 2 ? segments[1] : null;
  const knowledgeProjectId =
    rootSegment === 'knowledge' && segments.length >= 2 ? segments[1] : null;
  const workspaceProjectId =
    rootSegment === 'projects' && segments.length >= 2 && segments[1] !== 'new'
      ? segments[1]
      : null;
  const profileProjectId =
    rootSegment === 'projects' && segments[2] === 'profile' ? segments[1] : null;
  const projectId = knowledgeProjectId ?? workspaceProjectId ?? profileProjectId;

  const sessionQuery = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
    staleTime: 60_000,
    retry: false,
  });
  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
    staleTime: 60_000,
    retry: false,
  });

  const sessionTitle = truncateBreadcrumbText(sessionQuery.data?.requirement_text ?? '');
  const projectName = projectQuery.data?.name?.trim() ?? '';

  return useMemo(() => {
    if (segments.length === 0) return 'Dashboard';
    if (rootSegment === 'analysis') return '新建分析';
    if (rootSegment === 'settings') {
      return segments[1] === 'mcp' ? 'Agent 集成 / MCP 管理' : '系统设置';
    }
    if (rootSegment === 'integrations') return 'Agent 集成 / MCP 管理';
    if (rootSegment === 'search') return '全局搜索';

    if (rootSegment === 'sessions') {
      const parts = ['分析会话'];
      if (sessionId) {
        parts.push(sessionTitle || '会话详情');
        const subpage = segments[2];
        if (subpage && SESSION_SUBPAGE_MAP[subpage]) {
          parts.push(SESSION_SUBPAGE_MAP[subpage]);
        }
        if (subpage === 'report' && segments[3] === 'release') {
          parts.push('版本发布');
        }
      }
      return parts.join(' / ');
    }

    if (rootSegment === 'knowledge') {
      const parts = ['知识库'];
      if (knowledgeProjectId) {
        if (projectName) parts.push(projectName);
        const subpage = segments[2];
        parts.push(KNOWLEDGE_SUBPAGE_MAP[subpage] ?? (subpage ? '知识详情' : '总览'));
      }
      return parts.join(' / ');
    }

    if (rootSegment === 'projects') {
      const parts = ['项目管理'];
      if (profileProjectId) {
        if (projectName) parts.push(projectName);
        parts.push('项目画像');
      } else if (workspaceProjectId) {
        if (projectName) parts.push(projectName);
        const sub = segments[2];
        const cognitionSub = segments[3] ?? '';
        const subLabel =
          sub === 'cognition'
            ? cognitionSub === 'blueprint' || cognitionSub === 'profile' || cognitionSub === 'domain' || cognitionSub === 'architecture' || cognitionSub === 'data' || cognitionSub === 'governance' || cognitionSub === 'runtime'
              ? '认知蓝图'
              : cognitionSub === 'graph'
                ? '认知图谱'
                : cognitionSub === 'modules'
                  ? '业务模块'
                  : cognitionSub === 'evolution'
                    ? '认知演进'
                    : '认知概览'
            : sub === 'knowledge'
              ? (KNOWLEDGE_SUBPAGE_MAP[segments[3] ?? ''] ?? '知识总览')
              : sub === 'analysis'
                ? '分析'
                : sub === 'activity'
                  ? '认知演进'
                  : sub === 'sources'
                    ? '数据源'
                    : sub === 'settings'
                      ? '设置'
                      : '概览';
        parts.push(subLabel);
      }
      return parts.join(' / ');
    }

    return BREADCRUMB_ROOT_MAP[rootSegment] ?? 'Dashboard';
  }, [
    segments,
    rootSegment,
    sessionId,
    sessionTitle,
    knowledgeProjectId,
    workspaceProjectId,
    profileProjectId,
    projectName,
  ]);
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

  /** 判断导航项是否 active（系统设置与 Agent 集成在 /settings/mcp 下不重复高亮） */
  const isActive = (item: NavItemDef): boolean => {
    if (item.key === 'settings') return location.pathname === '/settings';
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

          {/* 全局快捷操作：新建分析（不再占用一级导航） */}
          <button
            type="button"
            onClick={() => navigate('/analysis/new')}
            style={{
              height: '32px',
              padding: '0 12px',
              border: '1px solid #7C3AED',
              borderRadius: 'var(--radius-md)',
              background: '#7C3AED',
              color: '#FFFFFF',
              fontSize: 'var(--text-sm)',
              fontFamily: 'inherit',
              cursor: 'pointer',
              whiteSpace: 'nowrap',
            }}
          >
            + 新建分析
          </button>

          {/* 操作图标 */}
          <TopbarIcons onSettingsClick={() => navigate('/settings')} />
        </header>

        {/* 内容区 */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px', background: '#F8F8F8' }}>{children}</div>
      </div>
    </div>
  );
}

const searchItemStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: '8px',
  padding: '8px 12px',
  cursor: 'pointer',
  fontSize: 'var(--text-xs)',
  color: '#333333',
};

/** 搜索框：输入实时下拉建议，回车跳转全局搜索结果页 */
function SearchBox() {
  const navigate = useNavigate();
  const [focused, setFocused] = useState(false);
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);

  const kw = debounced.trim();
  const { data: searchData, isFetching: searchFetching } = useQuery({
    queryKey: ['global-search', 'topbar', kw],
    queryFn: () => globalSearch({ q: kw, limit: 6 }),
    enabled: kw.length > 0,
    staleTime: 10_000,
  });

  const sessionHits = useMemo(
    () => (kw ? (searchData?.sessions ?? []).slice(0, 3) : []),
    [searchData, kw],
  );
  const projectHits = useMemo(
    () => (kw ? (searchData?.projects ?? []).slice(0, 3) : []),
    [searchData, kw],
  );
  const knowledgeHits = useMemo(
    () => (kw ? (searchData?.knowledge ?? []).slice(0, 3) : []),
    [searchData, kw],
  );

  const showDropdown = focused && query.trim().length > 0;
  const hasHits = sessionHits.length > 0 || projectHits.length > 0 || knowledgeHits.length > 0;

  const submit = (value?: string) => {
    const q = (value ?? query).trim();
    if (!q) return;
    setFocused(false);
    navigate(`/search?q=${encodeURIComponent(q)}`);
  };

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
        placeholder="搜索项目、会话、需求、知识..."
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => setFocused(true)}
        onBlur={() => setTimeout(() => setFocused(false), 120)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') submit();
          if (e.key === 'Escape') setFocused(false);
        }}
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
      {showDropdown && (
        <div
          style={{
            position: 'absolute',
            top: '40px',
            left: 0,
            right: 0,
            background: '#FFFFFF',
            border: '1px solid #E2E2E2',
            borderRadius: 'var(--radius-md)',
            boxShadow: '0 8px 24px rgba(0,0,0,0.12)',
            zIndex: 1000,
            maxHeight: '360px',
            overflowY: 'auto',
            padding: '4px 0',
          }}
        >
          {searchFetching && !hasHits ? (
            <div style={{ ...searchItemStyle, color: '#888888' }}>搜索中...</div>
          ) : !hasHits ? (
            <div style={{ ...searchItemStyle, color: '#888888' }}>无匹配结果，回车查看全局搜索</div>
          ) : (
            <>
              {projectHits.length > 0 && (
                <div style={{ padding: '4px 12px', fontSize: 11, color: '#888888' }}>项目</div>
              )}
              {projectHits.map((p) => (
                <div
                  key={p.id}
                  style={searchItemStyle}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setFocused(false);
                    navigate(`/projects/${p.id}`);
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.name}</span>
                  <span style={{ color: '#999999', flexShrink: 0 }}>项目</span>
                </div>
              ))}
              {sessionHits.length > 0 && (
                <div style={{ padding: '4px 12px', fontSize: 11, color: '#888888' }}>会话</div>
              )}
              {sessionHits.map((s) => (
                <div
                  key={s.session_id}
                  style={searchItemStyle}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setFocused(false);
                    navigate(`/sessions/${s.session_id}`);
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {s.requirement_text ? s.requirement_text.slice(0, 40) : '未命名会话'}
                  </span>
                  <span style={{ color: '#999999', flexShrink: 0 }}>{formatTimeAgo(s.created_at)}</span>
                </div>
              ))}
              {knowledgeHits.length > 0 && (
                <div style={{ padding: '4px 12px', fontSize: 11, color: '#888888' }}>知识</div>
              )}
              {knowledgeHits.map((item) => (
                <div
                  key={`${item.project_id}-${item.knowledge_id}`}
                  style={searchItemStyle}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setFocused(false);
                    navigate(
                      item.project_id
                        ? `/projects/${item.project_id}/knowledge/assets?node=${item.knowledge_id}`
                        : '/knowledge',
                    );
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {item.title || item.topic}
                  </span>
                  <span style={{ color: '#999999', flexShrink: 0 }}>{item.project_name || '知识'}</span>
                </div>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** Topbar 右侧操作图标（含通知面板：展示最近会话动态） */
function TopbarIcons({ onSettingsClick }: { onSettingsClick: () => void }) {
  const navigate = useNavigate();
  const [bellHovered, setBellHovered] = useState(false);
  const [settingsHovered, setSettingsHovered] = useState(false);
  const [bellOpen, setBellOpen] = useState(false);
  const bellRef = useRef<HTMLDivElement>(null);

  const { data: sessionsData } = useQuery({
    queryKey: ['notifications', 'recent-sessions'],
    queryFn: () => listSessions({ limit: 10 }),
    refetchInterval: 30_000,
  });

  const notifications = useMemo(
    () =>
      (sessionsData?.sessions ?? []).slice(0, 8).map((s) => ({
        id: s.session_id,
        text: s.requirement_text ? s.requirement_text.slice(0, 32) : '未命名会话',
        time: s.created_at,
        status: s.status,
      })),
    [sessionsData],
  );

  useEffect(() => {
    if (!bellOpen) return;
    const handler = (e: MouseEvent) => {
      if (bellRef.current && !bellRef.current.contains(e.target as Node)) {
        setBellOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [bellOpen]);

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
      <div ref={bellRef} style={{ position: 'relative' }}>
        <button
          onMouseEnter={() => setBellHovered(true)}
          onMouseLeave={() => setBellHovered(false)}
          onClick={() => setBellOpen((v) => !v)}
          style={iconBtnStyle(bellHovered)}
          title="通知（最近会话动态）"
        >
          <Bell size={18} />
          {notifications.length > 0 && (
            <span
              style={{
                position: 'absolute',
                top: '7px',
                right: '8px',
                width: '6px',
                height: '6px',
                borderRadius: '50%',
                background: '#7C3AED',
              }}
            />
          )}
        </button>
        {bellOpen && (
          <div
            style={{
              position: 'absolute',
              top: '42px',
              right: 0,
              width: '320px',
              background: '#FFFFFF',
              border: '1px solid #E2E2E2',
              borderRadius: 'var(--radius-md)',
              boxShadow: '0 8px 24px rgba(0,0,0,0.12)',
              zIndex: 1000,
              overflow: 'hidden',
            }}
          >
            <div style={{ padding: '10px 14px', borderBottom: '1px solid #EEEEEE', fontSize: 'var(--text-xs)', fontWeight: 600, color: '#555555' }}>
              最近会话动态
            </div>
            {notifications.length === 0 ? (
              <div style={{ padding: '20px 14px', fontSize: 'var(--text-xs)', color: '#888888', textAlign: 'center' }}>
                暂无通知
              </div>
            ) : (
              <div style={{ maxHeight: '320px', overflowY: 'auto' }}>
                {notifications.map((n) => (
                  <div
                    key={n.id}
                    onClick={() => {
                      setBellOpen(false);
                      navigate(`/sessions/${n.id}`);
                    }}
                    style={{
                      padding: '10px 14px',
                      borderBottom: '1px solid #F2F2F2',
                      cursor: 'pointer',
                      fontSize: 'var(--text-xs)',
                    }}
                  >
                    <div style={{ color: '#333333', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {n.text}
                    </div>
                    <div style={{ color: '#999999', marginTop: 4 }}>
                      {sessionStatusConfig[n.status as SessionStatus]?.label ?? n.status} · {new Date(n.time).toLocaleString('zh-CN')}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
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
