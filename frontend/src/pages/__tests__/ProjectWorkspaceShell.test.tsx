import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getProjectMock = vi.fn();
const listProjectsMock = vi.fn();
vi.mock('@/api/projects', () => ({
  getProject: (...args: unknown[]) => getProjectMock(...args),
  listProjects: (...args: unknown[]) => listProjectsMock(...args),
}));
vi.mock('@/api/sessions', () => ({ getSession: vi.fn().mockResolvedValue(null) }));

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
    listProjectsMock.mockReset();
    getProjectMock.mockResolvedValue({ id: 'p-1', name: '医保项目', status: 'ready', source_type: 'git', description: '项目描述' });
    listProjectsMock.mockResolvedValue({ items: [{ id: 'p-1', name: '医保项目' }, { id: 'p-2', name: '另一个项目' }] });
    perm.current = { canManage: true, canWrite: true, canView: true, canReview: true, isGlobalAdmin: false };
  });

  it('renders one project context bar with name, single switcher, three tabs and settings gear', async () => {
    renderShell();
    expect(await screen.findByRole('heading', { level: 1, name: '医保项目' })).toBeInTheDocument();
    expect(screen.queryByText('项目描述')).not.toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: '项目导航' });
    const labels = Array.from(nav.querySelectorAll('a')).map((a) => a.textContent?.trim());
    expect(labels).toEqual(['总览', '认知', '数据源']);
    expect(screen.queryByText('变更分析')).not.toBeInTheDocument();
    expect(screen.getAllByRole('combobox', { name: '当前项目切换器' })).toHaveLength(1);
    expect(screen.queryByText('知识库')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '项目设置' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: '面包屑' })).toHaveTextContent('项目/医保项目');
  });

  it('hides project settings entry without manage capability', async () => {
    perm.current = { canManage: false, canWrite: false, canView: true, canReview: false, isGlobalAdmin: false };
    renderShell();
    expect(await screen.findByRole('heading', { level: 1, name: '医保项目' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '项目设置' })).not.toBeInTheDocument();
  });
});
