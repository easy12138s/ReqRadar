import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getPortfolioMock = vi.fn();
vi.mock('@/api/cognition', () => ({
  getPortfolio: (...args: unknown[]) => getPortfolioMock(...args),
}));

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: null, token: null, loading: false, login: vi.fn(), logout: vi.fn() }),
}));

import ProjectsPage from '@/pages/ProjectsPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProjectsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const dimensions = [
  'identity',
  'domain',
  'architecture',
  'technology',
  'data_integration',
  'governance',
  'runtime_evolution',
].map((key) => ({
  key,
  label: key,
  status: 'ready',
  item_count: 1,
  stale_count: 0,
  pending_count: 0,
  signals: [],
}));

describe('ProjectsPage portfolio', () => {
  beforeEach(() => {
    getPortfolioMock.mockReset();
  });

  it('renders portfolio summary and project card', async () => {
    getPortfolioMock.mockResolvedValue({
      items: [
        {
          id: 'p-1',
          name: '支付平台',
          description: '统一支付',
          status: 'ready',
          source_type: 'git',
          index_status: 'ready',
          profile_present: true,
          profile_status: 'present',
          knowledge_total: 12,
          module_count: 3,
          requirement_count: 5,
          pending_reviews: 1,
          attention_count: 2,
          latest_change_at: '2026-12-23T00:00:00+00:00',
          dimensions,
          tech_stack: { backend: ['FastAPI'] },
          cognition: { status: 'attention', attention_count: 2, knowledge_total: 12, pending_reviews: 1, index_status: 'ready', profile_present: true, dimensions_ready: 7, dimensions },
        },
      ],
      total: 1,
      summary: { total: 1, ready: 0, attention_required: 1, indexing: 0, no_cognition: 0 },
    });
    renderPage();
    expect(await screen.findByText('支付平台')).toBeInTheDocument();
    expect(screen.getByText('统一支付')).toBeInTheDocument();
    expect(screen.getByText('FastAPI')).toBeInTheDocument();
    expect(screen.getByText(/进入工作空间/)).toBeInTheDocument();
    expect(screen.getAllByText('需要关注').length).toBeGreaterThan(0);
  });

  it('renders no-cognition project degradation fields', async () => {
    getPortfolioMock.mockResolvedValue({
      items: [
        {
          id: 'p-2',
          name: '文档项目',
          description: null,
          status: 'creating',
          source_type: null,
          index_status: 'unknown',
          profile_present: false,
          profile_status: 'missing',
          knowledge_total: undefined,
          module_count: undefined,
          requirement_count: undefined,
          pending_reviews: undefined,
          attention_count: 0,
          dimensions: [],
          cognition: { status: 'no_cognition', attention_count: 0, knowledge_total: 0, pending_reviews: 0, index_status: 'unknown', profile_present: false, dimensions_ready: 0, dimensions: [] },
        },
      ],
      total: 1,
      summary: { total: 1, ready: 0, attention_required: 0, indexing: 0, no_cognition: 1 },
    });
    renderPage();
    expect(await screen.findByText('文档项目')).toBeInTheDocument();
    expect(screen.getByText(/无画像/)).toBeInTheDocument();
    expect(screen.getAllByText(/—/).length).toBeGreaterThan(0);
  });

  it('shows error fallback when portfolio request fails', async () => {
    getPortfolioMock.mockRejectedValue(new Error('boom'));
    renderPage();
    await waitFor(() => {
      expect(screen.getByText(/项目组合数据加载失败/)).toBeInTheDocument();
    });
  });

  it('shows empty state with onboarding link', async () => {
    getPortfolioMock.mockResolvedValue({
      items: [],
      total: 0,
      summary: { total: 0, ready: 0, attention_required: 0, indexing: 0, no_cognition: 0 },
    });
    renderPage();
    expect(await screen.findByText(/暂无项目/)).toBeInTheDocument();
  });
});
