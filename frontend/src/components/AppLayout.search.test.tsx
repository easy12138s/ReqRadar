import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));
vi.mock('@/api/projects', () => ({
  getProject: vi.fn().mockResolvedValue({ id: 'p-1', name: '项目一' }),
  listProjects: vi.fn().mockResolvedValue({ items: [] }),
}));
vi.mock('@/api/sessions', () => ({
  getSession: vi.fn().mockResolvedValue(null),
  listSessions: vi.fn().mockResolvedValue({ sessions: [] }),
}));
const globalSearchMock = vi.fn();
vi.mock('@/api/search', () => ({
  globalSearch: (...args: unknown[]) => globalSearchMock(...args),
}));

import AppLayout from '@/components/AppLayout';

function adminUser(): UserProfile {
  return {
    user_id: 'u1',
    username: 'admin',
    email: 'admin@example.com',
    role: 'admin',
    is_active: true,
    is_superuser: true,
    project_scope: ['p-1'],
    project_roles: { 'p-1': 'owner' },
  };
}

function renderLayout() {
  authUser.current = adminUser();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/dashboard']}>
        <AppLayout><div>内容</div></AppLayout>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AppLayout global search entry', () => {
  beforeEach(() => {
    localStorage.clear();
    globalSearchMock.mockReset();
    globalSearchMock.mockResolvedValue({ projects: [], sessions: [], knowledge: [], counts: { projects: 0, sessions: 0, knowledge: 0 } });
  });

  it('does not render a permanent topbar search input', () => {
    renderLayout();
    expect(screen.queryByPlaceholderText(/搜索项目、需求、知识、会话/)).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /全局搜索/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '搜索' })).toBeInTheDocument();
  });

  it('opens the search dialog from the icon, focuses input and closes with Escape', async () => {
    const user = userEvent.setup();
    renderLayout();
    await user.click(screen.getByRole('button', { name: '搜索' }));
    const input = await screen.findByRole('combobox', { name: '全局搜索' });
    expect(input).toHaveFocus();
    expect(screen.getByRole('dialog', { name: '全局搜索' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: '全局搜索' })).not.toBeInTheDocument();
  });

  it('opens the search dialog with Ctrl+K and Cmd+K', async () => {
    renderLayout();
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    expect(await screen.findByRole('dialog', { name: '全局搜索' })).toBeInTheDocument();
    await screen.findByRole('combobox', { name: '全局搜索' });
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    expect(await screen.findByRole('dialog', { name: '全局搜索' })).toBeInTheDocument();
  });
});
