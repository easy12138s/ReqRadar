import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getProjectMock = vi.fn();
const useAuthMock = vi.fn();

vi.mock('@/api/projects', () => ({
  getProject: (...args: unknown[]) => getProjectMock(...args),
}));
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => useAuthMock(),
}));

import ProjectGuard from '@/components/ProjectGuard';

function renderGuard(projectId = 'p-1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/projects/${projectId}`]}>
        <Routes>
          <Route
            path="/projects/:projectId"
            element={
              <ProjectGuard>
                <div>受保护的项目内容</div>
              </ProjectGuard>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const baseUser = {
  user_id: 'u1',
  username: 'pm',
  email: 'pm@example.com',
  role: 'user',
  is_active: true,
  is_superuser: false,
};

describe('ProjectGuard', () => {
  beforeEach(() => {
    getProjectMock.mockReset();
    useAuthMock.mockReset();
  });

  it('does not request project data when user cannot view the project', async () => {
    useAuthMock.mockReturnValue({ user: { ...baseUser, project_roles: {} }, loading: false });
    renderGuard();
    expect(await screen.findByText('无该项目访问权限')).toBeInTheDocument();
    expect(getProjectMock).not.toHaveBeenCalled();
  });

  it('renders children after project access is confirmed', async () => {
    useAuthMock.mockReturnValue({ user: { ...baseUser, project_roles: { 'p-1': 'pm' } }, loading: false });
    getProjectMock.mockResolvedValue({ id: 'p-1', name: '支付平台' });
    renderGuard();
    await waitFor(() => expect(screen.getByText('受保护的项目内容')).toBeInTheDocument());
    expect(getProjectMock).toHaveBeenCalledWith('p-1');
  });

  it('shows a safe error state when the project does not exist', async () => {
    useAuthMock.mockReturnValue({ user: { ...baseUser, project_roles: { 'p-1': 'pm' } }, loading: false });
    getProjectMock.mockRejectedValue(new Error('404'));
    renderGuard();
    expect(await screen.findByText('项目不存在或无法访问')).toBeInTheDocument();
  });
});
