import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  listSessions: vi.fn(),
  listProjects: vi.fn(),
}));
vi.mock('@/api/sessions', () => ({ listSessions: (...args: unknown[]) => apiMocks.listSessions(...args) }));
vi.mock('@/api/projects', () => ({ listProjects: (...args: unknown[]) => apiMocks.listProjects(...args) }));
vi.mock('@/api/cognition', () => ({ getCognition: vi.fn() }));
vi.mock('@/api/knowledge', () => ({ getKnowledgeOverview: vi.fn() }));

import SessionListPage from '@/pages/SessionListPage';

function adminUser(): UserProfile {
  return {
    user_id: 'u1',
    username: 'admin',
    email: 'admin@example.com',
    role: 'admin',
    is_active: true,
    is_superuser: true,
    project_scope: ['p1'],
    project_roles: { p1: 'owner' },
  };
}

function projectWriter(): UserProfile {
  return {
    user_id: 'u2',
    username: 'dev',
    email: 'dev@example.com',
    role: 'user',
    is_active: true,
    is_superuser: false,
    project_scope: ['p1'],
    project_roles: { p1: 'dev' },
  };
}

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderPage(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/analysis" element={<SessionListPage />} />
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SessionListPage analysis center', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authUser.current = adminUser();
    apiMocks.listProjects.mockResolvedValue({ items: [{ id: 'p1', name: '测试项目' }] });
    apiMocks.listSessions.mockResolvedValue({
      sessions: [
        {
          session_id: 's1',
          project_id: 'p1',
          status: 'COMPLETED',
          requirement_text: '分析需求摘要',
          total_reasoning_steps: 2,
          total_tool_calls: 1,
          last_checkpoint_version: 1,
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
    });
  });

  it('lists accessible sessions across projects with project filter and no evaluation entry', async () => {
    renderPage('/analysis');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '分析中心' })).toBeInTheDocument();
    expect(apiMocks.listSessions).toHaveBeenCalledWith({ limit: 100, project_id: undefined });
    expect(screen.getByLabelText('选择项目')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /评测与验证/ })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '分析需求摘要' })).toHaveAttribute('href', '/sessions/s1');
  });

  it('shows create entry without project filter for any project writer and opens global new page', async () => {
    authUser.current = projectWriter();
    renderPage('/analysis');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '新建分析' }));
    expect(await screen.findByTestId('location')).toHaveTextContent('/analysis/new');
  });

  it('filters project sessions and shows evaluation entry pointing to project evaluation', async () => {
    renderPage('/analysis?projectId=p1');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(apiMocks.listSessions).toHaveBeenCalledWith({ limit: 100, project_id: 'p1' });
    expect(screen.getByRole('link', { name: /评测与验证/ })).toHaveAttribute('href', '/projects/p1/evaluation');
    fireEvent.click(screen.getByRole('button', { name: '新建分析' }));
    expect(await screen.findByTestId('location')).toHaveTextContent('/analysis/new?projectId=p1');
  });

  it('hides create entry when filtered project has no write access even if another project is writable', async () => {
    authUser.current = {
      ...projectWriter(),
      project_scope: ['p1', 'p2'],
      project_roles: { p1: 'viewer', p2: 'dev' },
    };
    renderPage('/analysis?projectId=p1');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /评测与验证/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
  });

  it('hides evaluation and create entries for an inaccessible project filter', async () => {
    authUser.current = projectWriter();
    renderPage('/analysis?projectId=p2');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /评测与验证/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
  });
});
