import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getProjectMock = vi.fn();
vi.mock('@/api/projects', () => ({
  getProject: (...args: unknown[]) => getProjectMock(...args),
  listProjects: vi.fn().mockResolvedValue({ items: [] }),
}));

const perm = { current: { canManage: true, canWrite: true, canView: true, canReview: true, isGlobalAdmin: false } };
vi.mock('@/hooks/usePermission', () => ({ usePermission: () => perm.current }));

import ProjectWorkspaceShell from '@/pages/ProjectWorkspaceShell';

function renderShell() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1']}>
        <Routes>
          <Route path="/projects/:projectId" element={<ProjectWorkspaceShell />}>
            <Route index element={<div>总览内容</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ProjectWorkspaceShell navigation', () => {
  beforeEach(() => {
    getProjectMock.mockReset();
    getProjectMock.mockResolvedValue({ id: 'p-1', name: '医保项目', status: 'ready', source_type: 'git', description: '项目描述' });
    perm.current = { canManage: true, canWrite: true, canView: true, canReview: true, isGlobalAdmin: false };
  });

  it('shows exactly the four project first-level navigation entries', async () => {
    renderShell();
    expect(await screen.findByText('医保项目')).toBeInTheDocument();
    expect(screen.getByText('项目描述')).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: '项目导航' });
    const labels = Array.from(nav.querySelectorAll('a')).map((a) => a.textContent?.trim());
    expect(labels).toEqual(['总览', '认知', '变更分析', '数据源']);
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByText('知识库')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '项目设置' })).toBeInTheDocument();
  });

  it('hides project settings entry without manage capability', async () => {
    perm.current = { canManage: false, canWrite: false, canView: true, canReview: false, isGlobalAdmin: false };
    renderShell();
    expect(await screen.findByText('医保项目')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '项目设置' })).not.toBeInTheDocument();
  });
});
