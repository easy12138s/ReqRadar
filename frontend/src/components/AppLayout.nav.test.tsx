import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
const logout = vi.fn();
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout }),
}));
vi.mock('@/api/projects', () => ({
  getProject: vi.fn().mockResolvedValue({ id: 'p-1', name: '项目一' }),
  listProjects: vi.fn().mockResolvedValue({ items: [{ id: 'p-1', name: '项目一' }] }),
}));
vi.mock('@/api/sessions', () => ({
  getSession: vi.fn().mockResolvedValue(null),
  listSessions: vi.fn().mockResolvedValue({ sessions: [] }),
}));
vi.mock('@/api/search', () => ({ globalSearch: vi.fn().mockResolvedValue({ projects: [], sessions: [], knowledge: [], counts: { projects: 0, sessions: 0, knowledge: 0 } }) }));

import AppLayout from '@/components/AppLayout';

function user(role: 'admin' | 'pm'): UserProfile {
  return {
    user_id: 'u1',
    username: role,
    email: `${role}@example.com`,
    role,
    is_active: true,
    is_superuser: role === 'admin',
    project_scope: ['p-1'],
    project_roles: { 'p-1': 'pm' },
  };
}

function renderLayout(path = '/dashboard') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AppLayout><div>内容</div></AppLayout>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AppLayout global navigation', () => {
  beforeEach(() => { logout.mockReset(); localStorage.clear(); });

  it('renders a single horizontal topbar with logo, four modules plus settings for admin, and no sidebar', () => {
    authUser.current = user('admin');
    renderLayout();
    expect(screen.queryByRole('complementary', { name: '全局导航' })).not.toBeInTheDocument();
    expect(screen.queryByText('折叠侧栏')).not.toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: '主导航' });
    expect(Array.from(nav.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['工作台', '项目', '需求库', '分析中心', '系统设置']);
    expect(screen.getByRole('link', { name: 'ReqRadar 工作台' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '搜索' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /通知/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '用户菜单' })).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: '当前项目切换器' })).not.toBeInTheDocument();
  });

  it('hides system settings for non-admin users', () => {
    authUser.current = user('pm');
    renderLayout();
    const nav = screen.getByRole('navigation', { name: '主导航' });
    expect(Array.from(nav.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['工作台', '项目', '需求库', '分析中心']);
    expect(screen.queryByRole('link', { name: '系统设置' })).not.toBeInTheDocument();
  });

  it('offers a mobile menu trigger that exposes global navigation links', async () => {
    authUser.current = user('admin');
    const u = userEvent.setup();
    renderLayout();
    await u.click(screen.getByRole('button', { name: '打开导航菜单' }));
    const mobileNav = screen.getByRole('navigation', { name: '移动端导航' });
    expect(Array.from(mobileNav.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['工作台', '项目', '需求库', '分析中心', '系统设置']);
  });
});
