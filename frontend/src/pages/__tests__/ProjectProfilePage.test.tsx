import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getProjectMock = vi.fn();
const getProjectProfileMock = vi.fn();
const getCognitionMock = vi.fn();
const getProjectKnowledgeMock = vi.fn();
const rebuildProjectKnowledgeMock = vi.fn();

vi.mock('@/api/projects', () => ({
  getProject: (...args: unknown[]) => getProjectMock(...args),
  getProjectProfile: (...args: unknown[]) => getProjectProfileMock(...args),
}));
vi.mock('@/api/cognition', () => ({
  getCognition: (...args: unknown[]) => getCognitionMock(...args),
}));
vi.mock('@/api/knowledge', () => ({
  getProjectKnowledge: (...args: unknown[]) => getProjectKnowledgeMock(...args),
  putKnowledgeProfile: vi.fn(),
  rebuildProjectKnowledge: (...args: unknown[]) => rebuildProjectKnowledgeMock(...args),
}));
vi.mock('@/hooks/usePermission', () => ({
  usePermission: () => ({ canManage: true, canReview: true, canWrite: true, canView: true }),
}));
vi.mock('@/components/knowledge/NodeDetailDrawer', () => ({
  default: () => <div data-testid="node-detail-drawer">drawer</div>,
}));

import ProjectProfilePage from '@/pages/ProjectProfilePage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/cognition/blueprint']}>
        <Routes>
          <Route path="/projects/:projectId/cognition/blueprint" element={<ProjectProfilePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ProjectProfilePage rebuild entry', () => {
  beforeEach(() => {
    getProjectMock.mockReset();
    getProjectProfileMock.mockReset();
    getCognitionMock.mockReset();
    getProjectKnowledgeMock.mockReset();
    rebuildProjectKnowledgeMock.mockReset();
    getProjectMock.mockResolvedValue({ id: 'p-1', name: '测试项目', description: '' });
    getProjectProfileMock.mockResolvedValue({
      project_id: 'p-1',
      scan: { schema_version: 2, tech_stack: ['Python'], architecture_style: '分层架构' },
      knowledge_profile: null,
      derived: {},
      warnings: [],
    });
    getCognitionMock.mockResolvedValue({ dimensions: [], sources: [], recent_activity: [] });
    getProjectKnowledgeMock.mockResolvedValue({ items: [] });
    rebuildProjectKnowledgeMock.mockResolvedValue({
      project_id: 'p-1',
      created: 2,
      considered: 2,
      total: 2,
      pending: 2,
      batch_id: 'b-1',
      status: 'pending_review',
    });
  });

  it('submits profile rebuild candidates and refreshes profile query', async () => {
    renderPage();
    const button = await screen.findByRole('button', { name: '重建知识画像' });
    const user = userEvent.setup();
    await user.click(button);

    await waitFor(() => expect(rebuildProjectKnowledgeMock).toHaveBeenCalledWith('p-1'));
    await waitFor(() => expect(getProjectProfileMock.mock.calls.length).toBeGreaterThanOrEqual(2));
  });
});
