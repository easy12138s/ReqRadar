import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getProjectKnowledgeMock = vi.fn();
const queryKnowledgeMock = vi.fn();
const deprecateKnowledgeMock = vi.fn();
const getKnowledgeOverviewMock = vi.fn();

vi.mock('@/api/knowledge', () => ({
  getProjectKnowledge: (...args: unknown[]) => getProjectKnowledgeMock(...args),
  queryKnowledge: (...args: unknown[]) => queryKnowledgeMock(...args),
  deprecateKnowledge: (...args: unknown[]) => deprecateKnowledgeMock(...args),
  getKnowledgeOverview: (...args: unknown[]) => getKnowledgeOverviewMock(...args),
}));
vi.mock('@/components/knowledge/NodeDetailDrawer', () => ({
  default: () => <div data-testid="node-detail-drawer">drawer</div>,
}));
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: null, token: null }),
}));
vi.mock('@/api/cognition', () => ({
  submitNodeCreate: vi.fn(),
}));

import KnowledgeAssetsPage from '@/pages/KnowledgeAssetsPage';

const entry = {
  knowledge_id: 'k-1',
  project_id: 'p-1',
  knowledge_type: 'Requirement',
  node_type: 'Requirement',
  topic: '登录需求',
  title: '登录需求',
  content: '支持 OAuth 2.0 登录',
  content_preview: '支持 OAuth 2.0 登录',
  confidence: 0.9,
  freshness: 'active',
  status: 'approved',
  evidence_ids: [],
  created_at: '2026-12-20T00:00:00Z',
  updated_at: '2026-12-20T00:00:00Z',
  version: 1,
  tags: ['auth'],
  vector_ready: true,
};

function renderPage(entryPath = '/projects/p-1/knowledge/assets') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entryPath]}>
        <Routes>
          <Route path="/projects/:projectId/knowledge/assets" element={<KnowledgeAssetsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('KnowledgeAssetsPage', () => {
  beforeEach(() => {
    getProjectKnowledgeMock.mockReset();
    queryKnowledgeMock.mockReset();
    deprecateKnowledgeMock.mockReset();
    getKnowledgeOverviewMock.mockReset();
    getKnowledgeOverviewMock.mockResolvedValue(null);
    getProjectKnowledgeMock.mockResolvedValue({
      items: [entry],
      total: 1,
      freshness_summary: { active: 1 },
    });
  });

  it('renders card view and switches to table view via URL state', async () => {
    renderPage();
    expect(await screen.findByText('登录需求')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('搜索知识标题或内容（混合检索）…')).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: /表格/ }));

    await waitFor(() => expect(screen.getByRole('columnheader', { name: '主题' })).toBeInTheDocument());
    expect(screen.getByRole('tab', { name: /卡片/ })).toBeInTheDocument();
  });
});
