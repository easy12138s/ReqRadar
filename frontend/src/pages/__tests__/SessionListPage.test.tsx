import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';
import { AnalysisScopeProvider } from '@/context/AnalysisContext';
import { projectAnalysisScope } from '@/utils/analysisContext';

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

function renderPage(path: string, projectScope = false) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = projectScope
    ? <AnalysisScopeProvider scope={projectAnalysisScope('p1')}><SessionListPage /></AnalysisScopeProvider>
    : <SessionListPage />;
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        {page}
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SessionListPage analysis contexts', () => {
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

  it('global analysis center lists accessible sessions across projects and keeps project filter', async () => {
    renderPage('/analysis');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '分析中心' })).toBeInTheDocument();
    expect(apiMocks.listSessions).toHaveBeenCalledWith({ limit: 100, project_id: undefined });
  });

  it('loads project analysis sessions and provides global create entry', async () => {
    renderPage('/analysis?projectId=p1');
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(apiMocks.listSessions).toHaveBeenCalledWith({ limit: 100, project_id: 'p1' });
    expect(screen.getByRole('button', { name: '新建分析' })).toBeInTheDocument();
  });

  it('project-bound analysis auto binds current project and hides project selector', async () => {
    renderPage('/projects/p1/analysis', true);
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '变更分析' })).toBeInTheDocument();
    expect(apiMocks.listSessions).toHaveBeenCalledWith({ limit: 100, project_id: 'p1' });
    expect(screen.queryByLabelText('选择项目')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /评测与验证/ })).toHaveAttribute('href', '/projects/p1/evaluation');
    expect(screen.getByRole('link', { name: '分析需求摘要' })).toHaveAttribute('href', '/projects/p1/analysis/s1');
  });
});
