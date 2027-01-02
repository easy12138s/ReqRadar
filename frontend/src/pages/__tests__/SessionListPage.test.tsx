import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';
import { ANALYSIS_SESSION_LIFECYCLE_OPTIONS } from '@/constants/analysisLabels';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  listAnalysisSessions: vi.fn(),
  listProjects: vi.fn(),
}));
vi.mock('@/api/analysis', () => ({ listAnalysisSessions: (...args: unknown[]) => apiMocks.listAnalysisSessions(...args) }));
vi.mock('@/api/projects', () => ({ listProjects: (...args: unknown[]) => apiMocks.listProjects(...args) }));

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
    apiMocks.listProjects.mockResolvedValue({ items: [{ id: 'p1', name: '测试项目' }, { id: 'p2', name: '第二项目' }] });
    apiMocks.listAnalysisSessions.mockImplementation(({ status, limit }: { status?: string; limit?: number } = {}) => {
      const all = [
        {
          session_id: 's1',
          project_id: 'p1',
          title: '登录限流与锁定策略',
          status: 'COMPLETED',
          requirement_text: '分析需求摘要',
          latest_run: { id: 'r1', run_type: 'FULL_ANALYSIS', status: 'SUCCESS', rounds_used: 4, tool_calls_used: 6 },
          report_summary: { artifact_type: 'REPORT', revision_no: 2, quality_status: 'PASS' },
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ];
      const filtered = status ? all.filter((s) => s.status === status) : all;
      return Promise.resolve({ sessions: limit === 1 ? filtered.slice(0, 1) : filtered, total: filtered.length });
    });
  });

  it('lists cross-project sessions without project filter, with v1.3 columns and no legacy 0/v0 columns', async () => {
    renderPage('/analysis');
    expect(await screen.findByRole('link', { name: '登录限流与锁定策略' })).toHaveAttribute('href', '/sessions/s1');
    expect(apiMocks.listAnalysisSessions).toHaveBeenCalledWith(expect.objectContaining({ limit: 20, offset: 0, project_id: undefined }));
    expect(screen.getByLabelText('选择项目')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /评测与验证/ })).not.toBeInTheDocument();
    expect(screen.queryByText('推理步骤')).not.toBeInTheDocument();
    expect(screen.queryByText('检查点版本')).not.toBeInTheDocument();
    expect(screen.getAllByText('最新 Run').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Report v2').length).toBeGreaterThan(0);
    const statusSelect = screen.getByLabelText('会话状态') as HTMLSelectElement;
    expect(statusSelect.options).toHaveLength(ANALYSIS_SESSION_LIFECYCLE_OPTIONS.length);
  });

  it('shows create entry without project filter for any project writer and opens global new page', async () => {
    authUser.current = projectWriter();
    renderPage('/analysis');
    expect(await screen.findByRole('link', { name: '登录限流与锁定策略' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '新建分析' }));
    expect(await screen.findByTestId('location')).toHaveTextContent('/analysis/new');
  });

  it('filters project sessions server-side and shows evaluation entry pointing to project evaluation', async () => {
    renderPage('/analysis?projectId=p1');
    expect(await screen.findByRole('link', { name: '登录限流与锁定策略' })).toBeInTheDocument();
    expect(apiMocks.listAnalysisSessions).toHaveBeenCalledWith(expect.objectContaining({ project_id: 'p1' }));
    expect(screen.getByRole('link', { name: /评测与验证/ })).toHaveAttribute('href', '/projects/p1/evaluation');

    fireEvent.change(screen.getByLabelText('会话状态'), { target: { value: 'NEEDS_ATTENTION' } });
    await waitFor(() => {
      const lastCall = apiMocks.listAnalysisSessions.mock.calls.at(-1)?.[0];
      expect(lastCall).toMatchObject({ status: 'NEEDS_ATTENTION' });
    });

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
    expect(await screen.findByRole('link', { name: '登录限流与锁定策略' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /评测与验证/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
  });

  it('hides evaluation and create entries for an inaccessible project filter', async () => {
    authUser.current = projectWriter();
    renderPage('/analysis?projectId=p2');
    expect(await screen.findByRole('link', { name: '登录限流与锁定策略' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /评测与验证/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
  });
});
