import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  listProjects: vi.fn(),
  listProjectRequirements: vi.fn(),
  getProjectRequirement: vi.fn(),
  createRequirementTextDraft: vi.fn(),
  parseRequirementDocument: vi.fn(),
  publishRequirement: vi.fn(),
  previewRequirementArchive: vi.fn(),
  importRequirementArchive: vi.fn(),
  getPortfolio: vi.fn(),
}));
vi.mock('@/api/projects', () => apiMocks);
vi.mock('@/api/cognition', () => ({ getPortfolio: (...args: unknown[]) => apiMocks.getPortfolio(...args) }));

import RequirementsPage from '@/pages/RequirementsPage';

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

function renderPage(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/requirements" element={<RequirementsPage />} />
          <Route path="/requirements/:projectId/:documentId" element={<RequirementsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const docSummary = {
  id: 12,
  project_id: 'p1',
  title: '医保结算需求',
  content: '医保结算需求正文内容说明',
  release_code: 'REQ-1',
  status: 'ready',
  version: 1,
  source_files: [],
  latest_release_id: 34,
  latest_version: 2,
  latest_release_status: 'published',
  latest_sync_status: 'synced',
  latest_published_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
};

describe('RequirementsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authUser.current = adminUser();
    apiMocks.listProjects.mockResolvedValue({ items: [{ id: 'p1', name: '测试项目' }], stats: { p1: { session_count: 0, knowledge_count: 3, release_count: 2 } } });
    apiMocks.listProjectRequirements.mockResolvedValue({ items: [docSummary], total: 1 });
    apiMocks.getPortfolio.mockResolvedValue({
      items: [
        { id: 'p1', name: '测试项目', requirement_count: 5 },
        { id: 'p2', name: '另一项目', requirement_count: 0 },
      ],
      total: 2,
    });
    apiMocks.getProjectRequirement.mockResolvedValue({
      ...docSummary,
      releases: [
        {
          id: 34,
          project_id: 'p1',
          release_code: 'REQ-1',
          version: 2,
          title: '医保结算需求',
          content: '医保结算需求正文内容说明',
          status: 'published',
          sync_status: 'synced',
          context_json: { priority: 'P1', module: '医保' },
          published_at: '2026-12-01T00:00:00Z',
          created_at: null,
          updated_at: null,
        },
      ],
      latest_release: {
        id: 34,
        project_id: 'p1',
        release_code: 'REQ-1',
        version: 2,
        title: '医保结算需求',
        content: '医保结算需求正文内容说明',
        status: 'published',
        sync_status: 'synced',
        context_json: { priority: 'P1', module: '医保' },
        published_at: '2026-12-01T00:00:00Z',
        created_at: null,
        updated_at: null,
      },
    });
    apiMocks.publishRequirement.mockResolvedValue({
      id: 35,
      release_code: 'REQ-1',
      version: 3,
      title: '医保结算需求',
      content: '医保结算需求正文内容说明',
      status: 'published',
      context_json: {},
      published_at: '2026-12-02T00:00:00Z',
      created_at: null,
      updated_at: null,
      knowledge_sync_operation_id: 'req-sync:release:35:v3',
      requirement_key: 'REQ-1:v3',
      base_release_id: 34,
    });
  });

  it('shows cross-project requirement stats before a project is selected', async () => {
    renderPage('/requirements');
    expect(await screen.findByText(/请选择项目查看需求/)).toBeInTheDocument();
    expect(await screen.findByText(/全部项目需求节点/)).toHaveTextContent('5');
    expect(screen.getByText(/已发布版本/)).toHaveTextContent('2');
    expect(screen.getByText(/覆盖项目/)).toHaveTextContent('1/2');
    expect(apiMocks.listProjectRequirements).not.toHaveBeenCalled();
  });

  it('lists project requirements with stats, sync status and archive import entry', async () => {
    renderPage('/requirements?projectId=p1');
    expect(await screen.findByText('医保结算需求')).toBeInTheDocument();
    const stats = screen.getByText((_, element) => element?.tagName === 'SPAN' && (element.textContent ?? '').includes('条需求'));
    expect(stats).toHaveTextContent('共 1 条需求');
    expect(stats).toHaveTextContent('已发布 1');
    expect(stats).toHaveTextContent('已同步 1');
    expect(screen.getByText('已同步')).toBeInTheDocument();
    expect(screen.getByText('需求归档导入')).toBeInTheDocument();
  });

  it('publishes requirement independently without analysis session', async () => {
    renderPage('/requirements/p1/12');
    const titleInput = await screen.findByLabelText(/需求标题/);
    await waitFor(() => expect(titleInput).toHaveValue('医保结算需求'));
    fireEvent.change(screen.getByLabelText(/业务模块/), { target: { value: '医保' } });
    fireEvent.click(screen.getByRole('button', { name: '发布 v3' }));
    await waitFor(() => expect(apiMocks.publishRequirement).toHaveBeenCalled());
    const payload = apiMocks.publishRequirement.mock.calls[0][1];
    expect(payload).toMatchObject({
      requirement_document_id: 12,
      base_release_id: 34,
      title: '医保结算需求',
      priority: 'P1',
      module: '医保',
    });
    expect(payload.session_id).toBeUndefined();
  });
});
