import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getCognitionMock = vi.fn();
const getProjectKnowledgeMock = vi.fn();

vi.mock('@/api/cognition', () => ({
  getCognition: (...args: unknown[]) => getCognitionMock(...args),
  getCognitionAudit: vi.fn().mockResolvedValue(null),
  recomputeGovernance: vi.fn(),
}));
vi.mock('@/api/knowledge', () => ({
  getProjectKnowledge: (...args: unknown[]) => getProjectKnowledgeMock(...args),
}));
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: null, token: null }),
}));

import CognitionOverviewPage from '@/pages/CognitionOverviewPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/cognition']}>
        <Routes>
          <Route path="/projects/:projectId/cognition" element={<CognitionOverviewPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('CognitionOverviewPage', () => {
  beforeEach(() => {
    getCognitionMock.mockReset();
    getProjectKnowledgeMock.mockReset();
    getCognitionMock.mockResolvedValue({
      project: { id: 'p-1', name: '支付平台', status: 'ready', source_type: 'git', description: '统一支付' },
      scan: { architecture_style: '分层架构' },
      profile: { properties: { business_domain: '支付结算', architecture: '分层架构' } },
      sources: [{ source_id: 'repo:1', kind: 'git', index_status: 'ready', revision: 'abc' }],
      dimensions: [
        { key: 'domain', label: '业务领域', status: 'ready', item_count: 3, stale_count: 0, pending_count: 1, signals: [] },
        { key: 'architecture', label: '架构', status: 'partial', item_count: 2, stale_count: 1, pending_count: 0, signals: [] },
      ],
      attention: [{ kind: 'stale', count: 1, message: '存在过期认知', action: { route: '/projects/p-1/cognition/evolution', label: '查看演进' } }],
      recent_activity: [{ kind: 'update', title: '更新业务领域', at: '2026-12-20', actor: 'pm' }],
      generated_at: '2026-12-20T00:00:00Z',
    });
    const entry = {
      knowledge_id: 'k-1',
      project_id: 'p-1',
      knowledge_type: 'Requirement',
      node_type: 'Requirement',
      topic: '登录需求',
      title: '登录需求',
      content: '支持登录',
      confidence: 0.8,
      freshness: 'active',
      status: 'approved',
      evidence_ids: [],
      created_at: '2026-12-20T00:00:00Z',
      updated_at: '2026-12-20T00:00:00Z',
      properties: {},
    };
    getProjectKnowledgeMock.mockImplementation((_projectId: string, params?: { types?: string }) => {
      if (params?.types === 'Requirement') return Promise.resolve({ items: [entry], total: 1 });
      if (params?.types) return Promise.resolve({ items: [], total: 0 });
      return Promise.resolve({ items: [entry], total: 250 });
    });
  });

  it('renders cognition summary, dimensions and core entities', async () => {
    renderPage();
    expect(await screen.findByText('维度覆盖与缺失')).toBeInTheDocument();
    expect(screen.getByText('250')).toBeInTheDocument();
    expect(screen.getByText(/支付结算/)).toBeInTheDocument();
    expect(screen.getByText('重要需求')).toBeInTheDocument();
    expect(screen.getByText('登录需求')).toBeInTheDocument();
    expect(screen.getByText(/存在过期认知/)).toBeInTheDocument();
  });
});
