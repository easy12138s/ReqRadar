import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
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
vi.mock('@/api/search', () => ({ globalSearch: vi.fn().mockResolvedValue({ projects: [], sessions: [], knowledge: [], requirements: [] }) }));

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

function renderLayout() {
  localStorage.setItem('rr-sidebar-collapsed', '0');
  Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1440 });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/dashboard']}>
        <AppLayout><div>内容</div></AppLayout>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AppLayout global navigation', () => {
  beforeEach(() => { logout.mockReset(); });

  it('shows four global modules plus settings for admin', () => {
    authUser.current = user('admin');
    renderLayout();
    const nav = screen.getByRole('navigation', { name: '主导航' });
    expect(Array.from(nav.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['工作台', '项目', '需求库', '分析中心']);
    expect(screen.getByRole('complementary', { name: '全局导航' }).querySelector('a[href="/settings/general"]')).not.toBeNull();
  });

  it('hides system settings for non-admin users', () => {
    authUser.current = user('pm');
    renderLayout();
    expect(screen.getByRole('link', { name: '需求库' })).toHaveAttribute('href', '/requirements');
    expect(screen.getByRole('link', { name: '分析中心' })).toHaveAttribute('href', '/analysis');
    expect(screen.getByRole('complementary', { name: '全局导航' }).querySelector('a[href="/settings/general"]')).toBeNull();
  });
});
