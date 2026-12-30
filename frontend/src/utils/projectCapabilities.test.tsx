import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const getProjectKnowledgeMock = vi.fn();
vi.mock('@/api/knowledge', () => ({
  getProjectKnowledge: (...args: unknown[]) => getProjectKnowledgeMock(...args),
  getKnowledgeDetail: vi.fn(),
}));
const getModuleCodeMock = vi.fn();
const listCodeModulesMock = vi.fn();
vi.mock('@/api/cognition', () => ({
  getModuleCode: (...args: unknown[]) => getModuleCodeMock(...args),
  listCodeModules: (...args: unknown[]) => listCodeModulesMock(...args),
  submitNodeCreate: vi.fn(),
  updateKnowledgeNode: vi.fn(),
}));

import ProjectModulesPage from '@/pages/ProjectModulesPage';

function user(role: string): UserProfile {
  return {
    user_id: 'u1',
    username: 'tester',
    email: 't@example.com',
    role: 'user',
    is_active: true,
    is_superuser: false,
    project_scope: ['p-1'],
    project_roles: { 'p-1': role },
  };
}

function renderModules() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/cognition/structure']}>
        <Routes>
          <Route path="/projects/:projectId/cognition/structure" element={<ProjectModulesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('project role capabilities', () => {
  it('derives capabilities from project_roles without new RBAC', () => {
    expect(getProjectCapabilities(user('viewer'), 'p-1')).toMatchObject({
      canView: true,
      canWrite: false,
      canReview: false,
      canManage: false,
    });
    expect(getProjectCapabilities(user('dev'), 'p-1')).toMatchObject({
      canView: true,
      canWrite: true,
      canReview: false,
      canManage: false,
    });
    expect(getProjectCapabilities(user('pm'), 'p-1')).toMatchObject({
      canView: true,
      canWrite: true,
      canReview: true,
      canManage: true,
    });
    expect(getProjectCapabilities(user('owner'), 'p-1').canManage).toBe(true);
    expect(
      getProjectCapabilities(
        { ...user('viewer'), is_superuser: true, project_roles: null },
        'p-1',
      ).canManage,
    ).toBe(true);
    expect(getProjectCapabilities(user('viewer'), 'other-project').canView).toBe(false);
  });

  beforeEach(() => {
    getProjectKnowledgeMock.mockReset();
    getModuleCodeMock.mockReset();
    listCodeModulesMock.mockReset();
    getProjectKnowledgeMock.mockResolvedValue({ items: [], total: 0 });
    listCodeModulesMock.mockResolvedValue({ items: [], total: 0 });
  });

  it('hides write actions for viewer and shows for dev', async () => {
    authUser.current = user('viewer');
    const { unmount } = renderModules();
    await waitFor(() => expect(getProjectKnowledgeMock).toHaveBeenCalled());
    expect(screen.queryByText('新建模块')).not.toBeInTheDocument();
    unmount();

    authUser.current = user('dev');
    renderModules();
    expect(await screen.findByText('新建模块')).toBeInTheDocument();
  });

  it('shows parsed code modules as fallback in code directory view', async () => {
    authUser.current = user('viewer');
    listCodeModulesMock.mockResolvedValue({
      items: [
        {
          id: 'cm-1',
          module_type: 'class',
          qualified_name: 'services.order.OrderService',
          short_name: 'OrderService',
          file_path: 'services/order/order_service.py',
          line_start: 1,
          line_end: 20,
          signature: null,
        },
      ],
      total: 1,
    });
    renderModules();
    fireEvent.click(await screen.findByRole('tab', { name: /代码结构/ }));
    expect(await screen.findByText('OrderService')).toBeInTheDocument();
    expect(screen.getByTitle('services/order/order_service.py')).toBeInTheDocument();
  });

  it('debounces server-side code search input', async () => {
    authUser.current = user('viewer');
    renderModules();
    fireEvent.click(await screen.findByRole('tab', { name: /代码结构/ }));
    await waitFor(() => expect(listCodeModulesMock).toHaveBeenCalled());
    listCodeModulesMock.mockClear();
    const input = screen.getByLabelText('搜索模块或代码');
    fireEvent.change(input, { target: { value: 'O' } });
    fireEvent.change(input, { target: { value: 'Order' } });
    await waitFor(() =>
      expect(listCodeModulesMock).toHaveBeenCalledWith('p-1', {
        limit: 20,
        offset: 0,
        q: 'Order',
      }),
    );
    expect(listCodeModulesMock.mock.calls.some((call) => call[1]?.q === 'O')).toBe(false);
  });
});
